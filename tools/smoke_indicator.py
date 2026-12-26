"""Verifica el indicador de la distribución instalada sin conectar a Redis."""

import argparse
from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


def visible(handle: object) -> bool:
    """Consulta al sistema que posee el icono, fuera del estado del supervisor."""
    if sys.platform == "darwin":
        return bool(
            handle.isVisible() and handle.button().image() and handle.menu().numberOfItems() == 3
        )
    import ctypes
    from ctypes import wintypes
    from src.desktop.windows_tray import ICON_ID

    class Identifier(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("window", wintypes.HWND),
            ("icon", wintypes.UINT),
            ("guid", ctypes.c_ubyte * 16),
        ]

    icon = Identifier(ctypes.sizeof(Identifier), handle, ICON_ID)
    rect = wintypes.RECT()
    result = ctypes.windll.shell32.Shell_NotifyIconGetRect(ctypes.byref(icon), ctypes.byref(rect))
    return result == 0 and rect.right > rect.left and rect.bottom > rect.top


def capture(path: Path) -> None:
    """Guarda la pantalla real del runner mediante herramientas del sistema."""
    if sys.platform == "darwin":
        subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-t", "png", str(path)], timeout=20, check=True
        )
    else:
        script = """
        $ErrorActionPreference = 'Stop'
        Add-Type -AssemblyName System.Drawing, System.Windows.Forms
        $bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
        $bitmap = [System.Drawing.Bitmap]::new($bounds.Width, $bounds.Height)
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
            $bitmap.Save($env:PYAO_SCREENSHOT, [System.Drawing.Imaging.ImageFormat]::Png)
        } finally {
            $graphics.Dispose()
            $bitmap.Dispose()
        }
        """
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "PYAO_SCREENSHOT": str(path)},
            timeout=20,
            check=True,
        )
    if not path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Captura PNG inválida")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    args.output = args.output.resolve()
    if sys.platform not in {"win32", "darwin"}:
        parser.error("Este backend se verifica en Windows y macOS. Linux usa el puente GTK.")
    from src import __version__
    from src.desktop import indicator
    from src.desktop.tray import Action
    from src.runtime_paths import data_dir

    args.output.mkdir(parents=True, exist_ok=True)
    proof = {
        "platform": sys.platform,
        "visible": False,
        "version_without_redis": False,
        "closed": False,
        "errors": [],
    }
    with tempfile.TemporaryDirectory(prefix="pyao-desktop-native-") as temporary, chdir(temporary):
        os.environ["PYAO_STATE_DIR"] = temporary
        os.environ["PYTHONUTF8"] = "1"
        server = indicator.ServerProcess(["--version"])
        original = indicator.supervise_tray

        def inspect(supervisor, tray):
            poll = tray.next_action
            start = time.monotonic()

            def check():
                action = poll()
                elapsed = time.monotonic() - start
                if elapsed >= 2:
                    proof["visible"] = visible(tray.handle)
                    proof["status"] = server.title()
                    proof["version_without_redis"] = (
                        server.process is not None
                        and server.process.poll() == 0
                        and server.log.read_text(encoding="utf-8").strip().endswith(__version__)
                    )
                    if elapsed >= 30 or (proof["visible"] and proof["version_without_redis"]):
                        if args.capture:
                            capture(args.output / "desktop.png")
                        return Action.DETACH
                return action

            tray.next_action = check
            original(supervisor, tray)

        try:
            with patch.object(indicator, "supervise_tray", inspect):
                status = indicator.native_indicator(
                    server, data_dir() / "desktop/icons/pyao-server-128.png"
                )
            proof["closed"] = status == 0
        except Exception as error:
            proof["errors"].append(repr(error))
        finally:
            if server.process and server.process.poll() is None:
                server.process.kill()
                server.process.wait(timeout=5)
            if server.log.exists():
                (args.output / "server-version.log").write_bytes(server.log.read_bytes())
    proof["passed"] = (
        all(proof[k] for k in ("visible", "version_without_redis", "closed"))
        and not proof["errors"]
    )
    (args.output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(json.dumps(proof))
    if not proof["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
