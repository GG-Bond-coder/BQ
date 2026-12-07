"""Launch the native workbench without changing the installed VeighNa environment.

Use the VeighNa interpreter for Qt; the workbench invokes the research venv
for data and backtests. ``--check`` checks prerequisites without opening a window.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import traceback


ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "local" / "gui"
ERROR_LOG = LOG_DIR / "launch-error.log"


def prepare_paths() -> None:
    os.chdir(ROOT)
    source = str(ROOT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def notify_error(message: str, no_dialog: bool) -> None:
    if no_dialog or os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, message, "BILLIONAIRE QUANT · 启动诊断", 0x10
        )
    except Exception:
        # The error log remains the authoritative diagnostic if no desktop is available.
        pass


def prerequisites() -> dict:
    errors = []
    qt_version = None
    try:
        import PySide6
        from PySide6 import QtCore, QtWidgets  # noqa: F401
        qt_version = PySide6.__version__
    except ImportError as exc:
        errors.append("当前解释器缺少可用的 PySide6：" + str(exc))
    backend = ROOT / ".venv" / "Scripts" / "python.exe"
    if not backend.is_file():
        errors.append("研究环境缺少 python.exe：" + str(backend))
    gui_module = ROOT / "src" / "personal_quant" / "gui.py"
    gui_package = ROOT / "src" / "personal_quant" / "gui" / "__init__.py"
    if not gui_module.is_file() and not gui_package.is_file():
        errors.append("界面入口尚未安装：personal_quant.gui")
    return {
        "ok": not errors,
        "root": str(ROOT),
        "gui_python": sys.executable,
        "python_bits": struct.calcsize("P") * 8,
        "qt_version": qt_version,
        "research_python": str(backend),
        "gui_module": str(gui_module if gui_module.is_file() else gui_package),
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BILLIONAIRE QUANT 原生桌面启动入口")
    parser.add_argument("--check", action="store_true", help="只检查依赖和路径，不打开窗口")
    parser.add_argument("--no-dialog", action="store_true", help="错误只记录日志，适合自动化检测")
    args = parser.parse_args(argv)
    try:
        prepare_paths()
        check = prerequisites()
        (LOG_DIR / "launch-check.json").write_text(
            json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if args.check:
            if sys.stdout is not None:
                if hasattr(sys.stdout, "reconfigure"):
                    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
                print(json.dumps(check, ensure_ascii=False, indent=2))
            return 0 if check["ok"] else 1
        if not check["ok"]:
            raise RuntimeError("\n".join(check["errors"]))
        # pythonw has no console streams; keep diagnostic prints usable.
        if sys.stdout is None or sys.stderr is None:
            stream = (LOG_DIR / "gui-console.log").open("a", encoding="utf-8", buffering=1)
            if sys.stdout is None:
                sys.stdout = stream
            if sys.stderr is None:
                sys.stderr = stream
        from personal_quant.gui import main as gui_main
        result = gui_main()
        return int(result) if isinstance(result, int) else 0
    except Exception as exc:
        details = f"\n[{datetime.now().astimezone().isoformat()}] {sys.executable}\n{traceback.format_exc()}"
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with ERROR_LOG.open("a", encoding="utf-8") as handle:
                handle.write(details)
        except OSError:
            pass
        message = (
            "量化工作台启动未完成。\n\n"
            + str(exc)
            + "\n\n请使用项目目录的“启动量化平台.cmd”查看诊断，"
            + "或检查 PERSONAL_QUANT_GUI_PYTHON 指向带 PySide6 的 Python。"
            + "\n\n诊断日志：\n"
            + str(ERROR_LOG)
        )
        if sys.stderr is not None:
            print(message, file=sys.stderr)
        notify_error(message, args.no_dialog)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
