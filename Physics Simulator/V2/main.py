#!/usr/bin/env python3
"""
main.py - V2 entry point: `python main.py`, or the PyInstaller onedir exe.

Frozen-aware logging: when packaged with PyInstaller (sys.frozen), the log
goes next to the exe if writable, else to the cwd / temp dir. Shaders,
environments and materials are all in-code, so the frozen build needs no
data files.
"""
from __future__ import annotations

import logging
import sys
import tempfile
import traceback
from pathlib import Path


def _log_path() -> Path:
    here = Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        candidates = [Path(sys.executable).resolve().parent, Path.cwd(), Path(tempfile.gettempdir())]
    else:
        candidates = [here]
    for directory in candidates:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / "._physics_write_test"
            probe.touch()
            probe.unlink()
            return directory / "physics_v2.log"
        except OSError:
            continue
    return here / "physics_v2.log"


LOG_PATH = _log_path()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8"),
    ],
)
logging.getLogger("OpenGL.acceleratesupport").setLevel(logging.WARNING)
_logger = logging.getLogger("uncaught")


def _log_uncaught(exc_type, exc_value, exc_tb) -> None:
    _logger.critical(
        "UNCAUGHT EXCEPTION:\n%s",
        "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
    )
    sys.__excepthook__(exc_type, exc_value, exc_tb)


sys.excepthook = _log_uncaught


def main() -> int:
    from PyQt6.QtGui import QSurfaceFormat
    from PyQt6.QtWidgets import QApplication

    # OpenGL 3.3 core + MSAA, requested before any widget is created.
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setSamples(4)
    fmt.setDepthBufferSize(24)
    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    app.setApplicationName("Physics Sandbox")
    app.setOrganizationName("PhysicsSandboxV2")

    from ui.main_window import MainWindow

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
