# Iconos y bandeja

Ambos iconos son vectores propios, con licencia MIT en la carpeta del recurso. `tools/build_icons.py` genera PNG de 16 a 1024 píxeles y contenedores ICO e ICNS con manifiesto SHA256. Sólo requiere ImageMagick para regenerar fuentes; el juego no lo requiere.

El cliente utiliza `StatusIndicator` de Godot en Windows y macOS. En Linux utiliza el pequeño puente GTK3/Ayatana `pyao-tray`, compilado con `python tools/build_tray.py`; requiere los paquetes de desarrollo `libgtk-3-dev` y `libayatana-appindicator3-dev` durante la construcción. Snap instala las bibliotecas de ejecución. Un escritorio sin host de indicadores conserva la ventana accesible. La opción de minimizar a bandeja está desactivada por defecto; el juego continúa conectado al minimizarse.

El servidor normal sigue siendo `pyao-server`: `--help`, `--version` y los procesos sin escritorio no importan bibliotecas gráficas. `pyao-server-indicator` es un supervisor opcional, con menú de registros, parada gradual y cierre del indicador. Sólo inicia y señaliza su propio proceso; no inicia ni detiene Redis. **Cerrar el indicador deja el servidor funcionando**; «Detener servidor» envía la señal gradual que usa el CLI. El título muestra el proceso real, no presupone que el puerto ya esté listo. Sus registros privados se guardan en `state_dir()/logs/indicator-PID.log`.

En Linux se compila `pyao-tray` y se coloca en PATH. El checkout también lo encuentra en `build/desktop`. Snap incluye el puente y un lanzador separado. El wheel incluye los iconos del servidor y el código C del puente.

## Windows y macOS

Los portables incluyen el extra de escritorio según el sistema. Al instalar desde el wheel, usar CPython 3.14 estándar y `uv pip install 'pyao-server[desktop]'`. Las ruedas de pywin32 312 para Python 3.14 requieren la ABI estándar de CPython. Para probar desde el repositorio usar `uv run --python 3.14 --locked --extra desktop pyao-server-indicator`.

| Sistema | Integración |
| --- | --- |
| Windows | [pywin32](https://pypi.org/project/pywin32/) carga el ICO con Win32 y registra el icono en [el área de notificaciones](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shell_notifyicona). El menú se abre con clic izquierdo o derecho. |
| macOS Intel y ARM | [PyObjC Cocoa](https://pypi.org/project/pyobjc-framework-Cocoa/) carga el PNG en AppKit y crea el menú de la [barra de estado](https://developer.apple.com/documentation/appkit/nsstatusbar) en el hilo principal. |

El cambio del [issue #641](https://github.com/cavazquez/pyao-server/issues/641) elimina la dependencia de pystray y Pillow que introducía el [aviso GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9). La [validación de escritorio](../.github/workflows/desktop.yml) audita el extra en cada plataforma sin exceptuar avisos. Luego arma el portable, comprueba que se pueda reubicar y ejecuta [la prueba del indicador](../tools/smoke_indicator.py) con el intérprete privado. El proceso de prueba usa `--version` y termina sin conectar a Redis.

La prueba consulta el [rectángulo del icono en Windows](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shell_notifyicongetrect) o la [visibilidad del elemento de macOS](https://developer.apple.com/documentation/appkit/nsstatusitem/isvisible). Conserva el estado, la versión y una captura PNG del escritorio del runner. Usar `--capture` sólo en escritorios de prueba sin datos privados.

Para el cliente, consultar [StatusIndicator de Godot](https://docs.godotengine.org/en/stable/classes/class_statusindicator.html) y [Ayatana en Linux](https://github.com/AyatanaIndicators/libayatana-appindicator).
