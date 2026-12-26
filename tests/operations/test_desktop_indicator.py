"""El indicador sólo controla su hijo; cerrar la bandeja no mata el servidor."""

import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - disposable test children
import sys
import time
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from src.desktop.indicator import ServerProcess, linux_indicator, native_indicator, supervise_tray
from src.desktop.tray import MENU, Action, Tray


def wait_ready(process, log):
    """Espera al hijo de ensayo sin acceder a una partida.

    Raises:
        TimeoutError: Si el proceso temporal no publica READY.
    """
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if log.exists() and "READY" in log.read_text():
            return
        time.sleep(0.02)
    process.kill()
    message = "El proceso de ensayo no inició a tiempo"
    raise TimeoutError(message)


def test_stop_is_graceful_and_only_signals_own_process(tmp_path, monkeypatch):
    """La señal de parada ejecuta el cierre del hijo y conserva al otro proceso."""
    monkeypatch.setenv("PYAO_STATE_DIR", str(tmp_path))
    done = tmp_path / "closed"
    script = (
        "import signal,time,pathlib,sys; "
        "signal.signal(signal.SIGINT, lambda *_: "
        f"(pathlib.Path({str(done)!r}).write_text('closed'), sys.exit(0))); "
        "print('READY',flush=True); time.sleep(30)"
    )
    original = subprocess.Popen
    supervisor = ServerProcess([])

    def start_owned(_command, *, stdout, stderr, start_new_session: bool, creationflags: int):
        return original(
            [sys.executable, "-c", script],
            stdout=stdout,
            stderr=stderr,
            start_new_session=start_new_session,
            creationflags=creationflags,
        )

    with original([sys.executable, "-c", "import time; time.sleep(30)"]) as unrelated:
        try:
            with patch("src.desktop.indicator.subprocess.Popen", side_effect=start_owned):
                supervisor.start()
            process = supervisor.process
            assert process is not None
            wait_ready(process, supervisor.log)
            assert supervisor.log.stat().st_mode & 0o777 == 0o600
            supervisor.stop()
            process.wait(timeout=5)
            assert done.read_text() == "closed"
            assert unrelated.poll() is None
            assert "detenido (0)" in supervisor.title()
            supervisor.stop()  # Repetir tras terminar no señaliza otro PID.
        finally:
            if supervisor.process is not None and supervisor.process.poll() is None:
                supervisor.process.kill()
                supervisor.process.wait()
            unrelated.terminate()
            unrelated.wait()


@pytest.mark.parametrize("close_input_first", [False, True], ids=["detach", "closed-reader"])
def test_closing_indicator_detaches_instead_of_stopping_own_server(
    tmp_path, monkeypatch, close_input_first
):
    """Un bridge que cierra su menú conserva el hijo que ya había iniciado."""
    monkeypatch.setenv("PYAO_STATE_DIR", str(tmp_path))
    supervisor = ServerProcess([])
    bridge = tmp_path / "tray"
    bridge.write_text(
        f"#!{sys.executable}\nimport os,time\nfrom pathlib import Path\n"
        + ("os.close(0)\n" if close_input_first else "")
        + "print('READY',flush=True)\ndeadline=time.monotonic()+5\n"
        + f"owned_log=Path({str(supervisor.log)!r})\n"
        + "while not owned_log.exists() and time.monotonic()<deadline: time.sleep(0.01)\n"
        + "assert owned_log.exists(), 'El supervisor no inició su servidor'\n"
        + ("" if close_input_first else "print('DETACH',flush=True)\n")
    )
    bridge.chmod(0o755)
    original = subprocess.Popen
    bridges = []

    def start(
        command,
        *,
        stdin=None,
        stdout=None,
        stderr=None,
        text: bool = False,
        bufsize: int = -1,
        start_new_session: bool = False,
        creationflags: int = 0,
    ):
        if command[:3] == [sys.executable, "-m", "src.run_server"]:
            command = [
                sys.executable,
                "-c",
                "import time; print('READY',flush=True); time.sleep(30)",
            ]
            return original(
                command,
                stdout=stdout,
                stderr=stderr,
                start_new_session=start_new_session,
                creationflags=creationflags,
            )
        assert text
        process = original(command, stdin=stdin, stdout=stdout, text=True, bufsize=bufsize)
        bridges.append(process)
        return process

    try:
        with (
            patch("src.desktop.indicator.shutil.which", return_value=str(bridge)),
            patch("src.desktop.indicator.subprocess.Popen", side_effect=start),
        ):
            assert linux_indicator(supervisor, Path("icon.png")) == 0
        assert supervisor.process is not None
        assert supervisor.process.poll() is None
        assert len(bridges) == 1
        assert bridges[0].poll() is not None
        assert bridges[0].stdin.closed
        assert bridges[0].stdout.closed
    finally:
        if supervisor.process is not None:
            supervisor.process.send_signal(signal.SIGINT)
            supervisor.process.wait(timeout=5)


def test_native_menu_dispatches_only_selected_actions(tmp_path, monkeypatch):
    """El cierre separa la bandeja y sólo la acción explícita detiene el proceso."""
    monkeypatch.setenv("PYAO_STATE_DIR", str(tmp_path))
    assert set(MENU) == set(Action)
    for operations in ([Action.LOGS, None, Action.DETACH], [Action.STOP, Action.DETACH]):
        supervisor = ServerProcess([])
        labels: list[str] = []
        tray = Tray(object(), labels.append, iter(operations).__next__)
        with (
            patch.object(supervisor, "start") as start,
            patch.object(supervisor, "open_logs") as logs,
            patch.object(supervisor, "stop") as stop,
        ):
            supervise_tray(supervisor, tray)
        start.assert_called_once_with()
        assert logs.call_count == operations.count(Action.LOGS)
        assert stop.call_count == operations.count(Action.STOP)
        assert labels == [supervisor.title()]


def test_native_missing_backend_prevents_child(tmp_path, monkeypatch, capsys):
    """La dependencia puede faltar en instalaciones CLI que no requieren escritorio."""
    monkeypatch.setenv("PYAO_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "src.desktop.windows_tray", None)
    supervisor = ServerProcess([])
    with patch.object(supervisor, "start") as start:
        assert native_indicator(supervisor, tmp_path / "icon.png") == 2
    start.assert_not_called()
    assert "pyao-server[desktop]" in capsys.readouterr().err


def test_desktop_lock_is_native_and_isolated():
    """Cada extra nativo admite los iconos del paquete sin lectores de imágenes externos."""
    root = Path(__file__).resolve().parents[2]
    locked = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in locked["package"]}
    assert not {"pillow", "pystray"} & packages.keys()
    desktop = packages["pyao-server"]["optional-dependencies"]["desktop"]
    assert {(entry["name"], entry["marker"]) for entry in desktop} == {
        ("pywin32", "sys_platform == 'win32'"),
        ("pyobjc-framework-cocoa", "sys_platform == 'darwin'"),
    }
    icons = root / "data/desktop/icons"
    assert (icons / "pyao-server.ico").is_file()
    assert (icons / "pyao-server-128.png").is_file()
