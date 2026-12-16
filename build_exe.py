from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RELEASE_DIR = ROOT / "release"
ICON_WEBP = ROOT / "assets" / "backgrounds" / "avatar.webp"


def _make_ico(src_webp: Path, out_ico: Path) -> Path:
    from PIL import Image

    with Image.open(src_webp) as raw:
        img = raw.convert("RGBA")
        side = min(img.width, img.height)
        left = (img.width - side) // 2
        top = (img.height - side) // 2
        img = img.crop((left, top, left + side, top + side))
        img.save(out_ico, format="ICO", sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])
    return out_ico


def main() -> int:
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="minemap_pyinstaller_") as tmp:
        tmp_dir = Path(tmp)
        work_dir = tmp_dir / "work"
        spec_dir = tmp_dir / "spec"
        ico_path = _make_ico(ICON_WEBP, tmp_dir / "avatar.ico")

        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--noconsole",
            "--onefile",
            "--name",
            "MapTranslation",
            "--icon",
            str(ico_path),
            "--distpath",
            str(RELEASE_DIR),
            "--workpath",
            str(work_dir),
            "--specpath",
            str(spec_dir),
            "--add-data",
            f"{ROOT / 'minemap_translator' / 'ui' / 'web'};minemap_translator/ui/web",
            "--add-data",
            f"{ROOT / 'assets' / 'backgrounds'};assets/backgrounds",
            "--collect-data",
            "webview",
            "--collect-all",
            "pythonnet",
            "--collect-all",
            "clr_loader",
            "--collect-data",
            "certifi",
            "--exclude-module",
            "PyQt6",
            "--exclude-module",
            "PyQt5",
            "--exclude-module",
            "PySide6",
            "--exclude-module",
            "playwright",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "pytest",
            str(ROOT / "minemap_translator" / "__main__.py"),
        ]
        print("Running PyInstaller...")
        proc = subprocess.run(cmd, cwd=str(ROOT))
        if proc.returncode != 0:
            return proc.returncode

    exe_path = RELEASE_DIR / "MapTranslation.exe"
    if exe_path.is_file():
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"BUILD_OK: {exe_path} ({size_mb:.2f} MB)")
        return 0
    print("BUILD_FAILED: MapTranslation.exe not found", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
