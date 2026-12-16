from __future__ import annotations

import ctypes
import io
import json
import mimetypes
import sys
import tempfile
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ..config import APP_DIR, BUNDLE_DIR
from .bridge import AppBridge, discover_background_images

_LOCAL_WEB = Path(__file__).resolve().parent / "web"
WEB_DIR = _LOCAL_WEB if _LOCAL_WEB.is_dir() else (BUNDLE_DIR / "minemap_translator" / "ui" / "web")

mimetypes.add_type("image/webp", ".webp")

_BG_CACHE_LOCK = threading.Lock()
_BG_BLUR_CACHE: dict[str, tuple[str, bytes]] = {}
_BG_DISK_CACHE_DIR = Path(tempfile.gettempdir()) / "minemap_translator_bg_cache"


def _get_app_icon_ico() -> str | None:
    candidates = [
        APP_DIR / "assets" / "backgrounds" / "avatar.webp",
        APP_DIR / "assets" / "avatar.webp",
        APP_DIR / "assets" / "icon.ico",
        BUNDLE_DIR / "assets" / "backgrounds" / "avatar.webp",
        BUNDLE_DIR / "assets" / "avatar.webp",
        BUNDLE_DIR / "assets" / "icon.ico",
    ]
    src = next((p for p in candidates if p.is_file()), None)
    if src is None:
        return None
    if src.suffix.lower() == ".ico":
        return str(src)

    st = src.stat()
    ico_path = _BG_DISK_CACHE_DIR / f"app_icon_{src.stem}_{st.st_mtime_ns}_{st.st_size}.ico"
    if ico_path.is_file():
        return str(ico_path)

    try:
        from PIL import Image

        with Image.open(src) as raw_img:
            img = raw_img.convert("RGBA")
            side = min(img.width, img.height)
            left = (img.width - side) // 2
            top = (img.height - side) // 2
            img = img.crop((left, top, left + side, top + side))
            _BG_DISK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            img.save(
                ico_path,
                format="ICO",
                sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)],
            )
            return str(ico_path)
    except Exception:
        return None


def _get_preblurred_bg(target: Path) -> tuple[str, bytes]:
    st = target.stat()
    cache_key = f"{target}:{st.st_mtime_ns}:{st.st_size}"
    with _BG_CACHE_LOCK:
        cached = _BG_BLUR_CACHE.get(cache_key)
        if cached is not None:
            return cached

    disk_file = _BG_DISK_CACHE_DIR / f"{target.stem}_{st.st_mtime_ns}_{st.st_size}_v2.webp"
    if disk_file.is_file():
        result = ("image/webp", disk_file.read_bytes())
        with _BG_CACHE_LOCK:
            _BG_BLUR_CACHE[cache_key] = result
        return result

    try:
        from PIL import Image, ImageFilter

        with Image.open(target) as raw_img:
            img = raw_img.convert("RGB")
            max_w = 1080
            if img.width > max_w:
                new_h = max(1, int(round(img.height * (max_w / img.width))))
                img = img.resize((max_w, new_h), Image.Resampling.LANCZOS)
            blurred = img.filter(ImageFilter.GaussianBlur(radius=14))
            buf = io.BytesIO()
            blurred.save(buf, format="WEBP", quality=84)
            webp_bytes = buf.getvalue()
            result = ("image/webp", webp_bytes)
            try:
                _BG_DISK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                disk_file.write_bytes(webp_bytes)
            except Exception:
                pass
    except Exception:
        mime, _ = mimetypes.guess_type(str(target))
        result = (mime or "application/octet-stream", target.read_bytes())

    with _BG_CACHE_LOCK:
        _BG_BLUR_CACHE[cache_key] = result
    return result


class _FastHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def serve_forever(self, poll_interval: float = 0.1) -> None:
        try:
            super().serve_forever(poll_interval=poll_interval)
        except OSError:
            pass

    def stop_quickly(self) -> None:
        th = threading.Thread(target=self.shutdown, daemon=True)
        th.start()
        th.join(timeout=0.4)
        try:
            self.server_close()
        except Exception:
            pass


def create_web_server(port: int = 0, bridge: AppBridge | None = None) -> ThreadingHTTPServer:
    api = bridge or AppBridge()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_bytes(self, status: int, content_type: str, data: bytes, cache_control: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path_part = parsed.path

            if path_part.startswith("/bg/"):
                fname = urllib.parse.unquote(path_part[len("/bg/") :])
                bg_map = {p.name: p for p in discover_background_images()}
                target = bg_map.get(fname)
                if target is None or not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                ctype, data = _get_preblurred_bg(target)
                self._send_bytes(HTTPStatus.OK, ctype, data, cache_control="public, max-age=3600")
                return

            if path_part == "/world-icon":
                qs = urllib.parse.parse_qs(parsed.query)
                wpath = qs.get("path", [""])[0]
                if wpath:
                    icon_file = Path(wpath) / "icon.png"
                    if icon_file.is_file():
                        self._send_bytes(HTTPStatus.OK, "image/png", icon_file.read_bytes(), cache_control="public, max-age=600")
                        return
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            if path_part == "/" or path_part == "":
                path_part = "/index.html"
            target = (WEB_DIR / path_part.lstrip("/")).resolve()
            if not target.is_relative_to(WEB_DIR.resolve()) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            ctype = mime or "application/octet-stream"
            if path_part == "/index.html":
                html_text = target.read_text(encoding="utf-8")
                init_state = api.get_initial_state()
                ui_cfg = init_state.get("config", {}).get("ui", {})
                theme = "dark" if ui_cfg.get("theme") == "dark" else "light"
                try:
                    radius = max(0, min(20, int(ui_cfg.get("border_radius", 12))))
                except (TypeError, ValueError):
                    radius = 12
                html_text = html_text.replace(
                    '<html lang="zh-CN" data-theme="light">',
                    f'<html lang="zh-CN" data-theme="{theme}" style="--r: {radius}px;">',
                    1,
                )
                init_json = json.dumps(init_state, ensure_ascii=False).replace("</", "<\\/")
                inject = f'<script>window.__INITIAL_STATE__ = {init_json};</script>\n  <script src="app.js"></script>'
                html_text = html_text.replace('<script src="app.js"></script>', inject, 1)
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_text.encode("utf-8"))
                return
            if ctype.startswith(("text/", "application/javascript")):
                ctype += "; charset=utf-8"
            self._send_bytes(HTTPStatus.OK, ctype, target.read_bytes())

        def do_POST(self) -> None:
            if not self.path.startswith("/api/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            method_name = self.path[len("/api/") :].split("?", 1)[0]
            method = getattr(api, method_name, None)
            if method is None or method_name.startswith("_") or not callable(method):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown method {method_name}"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                args_dict = json.loads(raw.decode("utf-8")) if raw else {}
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON"})
                return
            try:
                if isinstance(args_dict, dict):
                    res = method(**args_dict)
                elif isinstance(args_dict, list):
                    res = method(*args_dict)
                else:
                    res = method()
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    return _FastHTTPServer(("127.0.0.1", port), Handler)


def run_desktop_app() -> None:
    import webview
    from webview.dom import DOMEventHandler

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("kofuneLove.MapTranslation")
        except Exception:
            pass

    app_icon = _get_app_icon_ico()

    for p in discover_background_images():
        try:
            _get_preblurred_bg(p)
        except Exception:
            pass

    bridge = AppBridge()
    initial_theme = bridge.get_initial_state().get("config", {}).get("ui", {}).get("theme", "light")
    bg_color = "#F2F5F9" if initial_theme == "light" else "#0E1013"
    server = create_web_server(port=0, bridge=bridge)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    window = webview.create_window(
        title="MapTranslation",
        url=f"http://127.0.0.1:{port}/",
        js_api=bridge,
        width=900,
        height=690,
        min_size=(700, 540),
        hidden=False,
        frameless=True,
        easy_drag=False,
        shadow=True,
        background_color=bg_color,
        text_select=True,
    )
    bridge.attach_window(window)

    def _on_before_show() -> None:
        form = bridge._winforms_form()
        if form is not None:
            try:
                form.Opacity = 0.0
            except Exception:
                pass

    window.events.before_show += _on_before_show
    # Fallback reveal timer so the window can never stay invisible if JS stalls
    reveal_fallback = threading.Timer(1.6, bridge.reveal_window)
    reveal_fallback.daemon = True
    reveal_fallback.start()

    def _on_loaded() -> None:
        try:
            def _handle_drop(e: dict[str, Any]) -> None:
                files = e.get("dataTransfer", {}).get("files", [])
                if files:
                    full_path = files[0].get("pywebviewFullPath")
                    if full_path:
                        safe_json = json.dumps(str(full_path))
                        window.evaluate_js(f"window.__onNativeFolderDrop && window.__onNativeFolderDrop({safe_json});")

            window.dom.document.events.drop += DOMEventHandler(_handle_drop, True, True)
            window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
        except Exception:
            pass

    def _on_closing() -> None:
        bridge.cancel_task()

    window.events.loaded += _on_loaded
    window.events.closing += _on_closing
    try:
        webview.start(icon=app_icon, debug=False)
    finally:
        bridge.cancel_task()
        server.stop_quickly()


def run_web_server(port: int = 18765) -> None:
    server = create_web_server(port=port)
    print(f"MineMap Web UI listening at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
