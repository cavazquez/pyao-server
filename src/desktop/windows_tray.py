"""Bandeja Win32 mediante el icono ICO incluido en el portable."""

from collections import deque
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import win32api
import win32con
import win32event
import win32gui

from src.desktop.tray import MENU, Action, Tray

ICON_ID = 1
CALLBACK = win32con.WM_APP + 1


@contextmanager
def status_item(image: Path) -> Generator[Tray]:
    """Registra ventana, menú e icono antes de iniciar el proceso del servidor.

    Yields:
        Bandeja válida hasta la salida del bloque, incluso ante error del supervisor.
    """
    pending: deque[Action] = deque()
    title = "PyAO Server"
    instance = win32api.GetModuleHandle(None)
    restarted = win32gui.RegisterWindowMessage("TaskbarCreated")

    def notify(operation: int) -> None:
        flags = win32gui.NIF_ICON | win32gui.NIF_TIP | win32gui.NIF_MESSAGE
        win32gui.Shell_NotifyIcon(operation, (hwnd, ICON_ID, flags, CALLBACK, icon, title))

    def update(text: str) -> None:
        nonlocal title
        title = text
        notify(win32gui.NIM_MODIFY)

    def dispatch(window: int, message: int, _wparam: int, event: int) -> int:
        if message == restarted:
            notify(win32gui.NIM_ADD)
        elif message == win32con.WM_CLOSE:
            pending.append(Action.DETACH)
        elif event in {win32con.WM_RBUTTONUP, win32con.WM_LBUTTONUP}:
            x, y = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(window)
            flags = win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY | win32con.TPM_RIGHTBUTTON
            selected = win32gui.TrackPopupMenu(menu, flags, x, y, 0, window, None)
            win32gui.PostMessage(window, win32con.WM_NULL, 0, 0)
            if selected:
                pending.append(Action(selected))
        return 0

    def next_action() -> Action | None:
        if not pending:
            win32event.MsgWaitForMultipleObjects((wake,), False, 500, win32event.QS_ALLINPUT)  # noqa: FBT003
            if win32gui.PumpWaitingMessages():
                return Action.DETACH
        return pending.popleft() if pending else None

    with ExitStack() as cleanup:
        wake = win32event.CreateEvent(None, False, False, None)  # noqa: FBT003
        cleanup.callback(wake.Close)
        menu = win32gui.CreatePopupMenu()
        cleanup.callback(win32gui.DestroyMenu, menu)
        for action, label in MENU.items():
            win32gui.AppendMenu(menu, win32con.MF_STRING, int(action), label)
        flags = win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE
        icon = win32gui.LoadImage(0, str(image), win32con.IMAGE_ICON, 0, 0, flags)
        cleanup.callback(win32gui.DestroyIcon, icon)
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = instance
        window_class.lpszClassName = "PyAOServerIndicator"
        window_class.lpfnWndProc = dict.fromkeys((CALLBACK, restarted, win32con.WM_CLOSE), dispatch)
        win32gui.RegisterClass(window_class)
        name = window_class.lpszClassName
        cleanup.callback(win32gui.UnregisterClass, name, instance)
        hwnd = win32gui.CreateWindow(name, name, 0, 0, 0, 0, 0, 0, 0, instance, None)
        cleanup.callback(win32gui.DestroyWindow, hwnd)
        notify(win32gui.NIM_ADD)
        cleanup.callback(win32gui.Shell_NotifyIcon, win32gui.NIM_DELETE, (hwnd, ICON_ID))
        yield Tray(hwnd, update, next_action)
