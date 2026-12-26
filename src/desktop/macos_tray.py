"""Indicador AppKit en el hilo principal, con ciclo de eventos acotado."""

from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import AppKit
import objc
from Foundation import NSDate, NSDefaultRunLoopMode, NSObject

from src.desktop.tray import MENU, Action, Tray


class PyAOTrayTarget(NSObject):
    """Recibe las selecciones del NSMenu durante la vida del indicador."""

    @objc.IBAction
    def select_(self, sender: Any) -> None:  # noqa: ANN401 - selector de AppKit
        """Traduce el identificador del elemento a una acción del supervisor."""
        self.pending.append(Action(sender.tag()))


@contextmanager
def status_item(image: Path) -> Generator[Tray]:
    """Conserva el delegado mientras la barra tiene el menú instalado.

    Yields:
        Indicador de la barra de estado del usuario.

    Raises:
        ValueError: Si falta la imagen de la distribución.
        RuntimeError: Si el sistema no puede mostrar el indicador.
    """
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    bitmap = AppKit.NSImage.alloc().initWithContentsOfFile_(str(image))
    if bitmap is None:
        message = f"Icono de PyAO ausente o inválido en {image}"
        raise ValueError(message)
    bitmap.setSize_((18, 18))
    target = PyAOTrayTarget.alloc().init()
    pending: deque[Action] = deque()
    target.pending = pending
    menu = AppKit.NSMenu.alloc().initWithTitle_("PyAO Server")
    for action, title in MENU.items():
        entry = menu.addItemWithTitle_action_keyEquivalent_(title, "select:", "")
        entry.setTarget_(target)
        entry.setTag_(int(action))

    def next_action() -> Action | None:
        with objc.autorelease_pool():
            until = NSDate.dateWithTimeIntervalSinceNow_(0.5)
            event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                AppKit.NSEventMaskAny,
                until,
                NSDefaultRunLoopMode,
                True,  # noqa: FBT003
            )
            if event is not None:
                app.sendEvent_(event)
            app.updateWindows()
        return pending.popleft() if pending else None

    bar = AppKit.NSStatusBar.systemStatusBar()
    item = bar.statusItemWithLength_(AppKit.NSSquareStatusItemLength)
    try:
        if item is None or item.button() is None:
            message = "No hay una barra de estado disponible en macOS"
            raise RuntimeError(message)
        item.button().setImage_(bitmap)
        item.setMenu_(menu)
        yield Tray(item, item.button().setToolTip_, next_action)
    finally:
        if item is not None:
            bar.removeStatusItem_(item)
