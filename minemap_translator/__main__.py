from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minemap_translator",
        description="Minecraft Java Edition map language translator (1.7.10 - 26.3+)",
    )
    parser.add_argument("--cli", metavar="WORLD_DIR", help="Run in headless CLI mode for the given world folder")
    parser.add_argument("--output", metavar="OUT_DIR", help="Output directory for exported translated world")
    parser.add_argument("--from", dest="source_lang", default=None, help="Source language code (e.g. en, auto, ja)")
    parser.add_argument("--to", dest="target_lang", default=None, help="Target language code (e.g. zh-CN, en, ja)")
    parser.add_argument("--engine", choices=["google", "llm", "mock"], default=None, help="Translation engine")
    parser.add_argument("--scan-only", action="store_true", help="Only scan world and print summary without exporting")
    parser.add_argument("--web", action="store_true", help="Start local web UI HTTP server for browser preview/testing")
    parser.add_argument("--port", type=int, default=18765, help="Port for --web mode (default: 18765)")
    return parser


def _run_cli(args: argparse.Namespace) -> int:
    from minemap_translator.config import get_language_info, load_config
    from minemap_translator.workflow.pipeline import default_output_dir, export_translated_world, scan_world

    cfg = load_config()
    if args.source_lang:
        cfg["source_lang"] = args.source_lang
    if args.target_lang:
        cfg["target_lang"] = args.target_lang
    if args.engine:
        cfg["engine"] = args.engine

    world_dir = Path(args.cli).expanduser().resolve()
    source_lang = cfg["source_lang"]
    target_lang = cfg["target_lang"]

    def on_scan_progress(msg: str) -> None:
        print(f"[Scan] {msg}")

    report = scan_world(world_dir, source_lang=source_lang, target_lang=target_lang, progress_cb=on_scan_progress)
    info = report.world_info
    print(
        f"World: {info.level_name} | Version: {info.version_name} (DataVersion={info.data_version}) | "
        f"Era: {info.era} | 26.x layout: {info.layout_26}"
    )
    print(f"Found {len(report.units)} unique strings ({report.total_occurrences} occurrences) in {report.elapsed_ms:.1f} ms")
    for cat, cnt in sorted(report.category_counts.items()):
        print(f"  - {cat}: {cnt}")

    if args.scan_only:
        return 0

    lang_info = get_language_info(target_lang)
    out_dir = Path(args.output).expanduser().resolve() if args.output else default_output_dir(world_dir, lang_info)

    def on_export_progress(done: int, total: int, cached: int, status: str) -> None:
        print(f"[Export {done}/{total} | cache={cached}] {status}")

    summary = export_translated_world(
        report,
        output_dir=out_dir,
        config=cfg,
        progress_cb=on_export_progress,
    )
    print(
        f"Exported to: {summary.output_dir}\n"
        f"Translated {summary.translated_units} unique strings "
        f"({summary.reused_cache_units} from cache, {summary.modified_files} modified files) "
        f"in {summary.elapsed_ms:.1f} ms"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.cli:
        return _run_cli(args)
    if args.web:
        from minemap_translator.ui.app import run_web_server

        run_web_server(port=args.port)
        return 0

    try:
        from minemap_translator.ui.app import run_desktop_app

        run_desktop_app()
    except Exception:
        import traceback

        from minemap_translator.config import APP_DIR

        (APP_DIR / "app_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
