# Alcance del tipado (#370)

## Control actual

Con Python 3.14 y las versiones fijadas en `uv.lock`, CI, pre-commit y `scripts/checks.sh` usan los mismos tres controles.

```sh
uv sync --locked --dev
uv run --locked python scripts/check_annotations.py
uv run --locked ty check
uv run --locked ty check tests --config 'src.include=["tests"]'
```

El primero aplica las reglas de anotaciones de Ruff, salvo la prohibición de `Any` explícito. El segundo verifica los tipos, incluidos los retornos y las asignaciones potencialmente inseguros. Los avisos hacen fallar el control. Los dos leen el alcance de `[tool.ty.src]` en [pyproject.toml](../pyproject.toml).

Se incluyen `src` completo, todos los scripts, las herramientas de empaquetado y rutas enumeradas, los dos diagnósticos de la raíz y `tests/test_typed_boundaries.py`. Se conservan las 23 utilidades del control anterior. También se comprueban el cliente Redis, la lectura de paquetes y los mixins del jugador que antes tenían excepciones. En el indicador de escritorio sólo se permiten las importaciones opcionales del sistema correspondiente en `windows_tray.py` (pywin32) y `macos_tray.py` (PyObjC). El flujo de escritorio instala y comprueba cada una en su plataforma.

El tercer control revisa todo `tests/`, con las mismas reglas estrictas y sin excepciones por diagnósticos históricos. Las aserciones verifican las respuestas opcionales, los dobles de prueba declaran el tipo esperado en su frontera y los casos de entradas inválidas conservan su propósito.

Decisión de esta auditoría: los 232 diagnósticos históricos están corregidos y los dos controles de ty exigen cero diagnósticos.

## Auditoría anterior

La ampliación inicial del control con mypy detectó 145 errores en 13 utilidades. Los issues #378 a #390 corrigieron ese lote. El [inventario histórico](type-audit.json) conserva los diagnósticos y la comprobación de conducta por archivo.

Las utilidades de benchmarks, regeneración de catálogos, diagnóstico de skills, verificación de Snap y análisis de pruebas se conservan con contratos explícitos. Los registros de cobertura, NPC y comerciantes usan `TypedDict`; las fronteras dinámicas de respuestas Redis y reportes JSON mantienen `Any` explícito. Los fixtures livianos del benchmark de índices siguen excluyendo conexiones y el modelo completo de NPC, que se mide por separado.

El diagnóstico manual de árboles usa los imports actuales y compara el NDJSON por sus campos, sin depender de los espacios del JSON. `test_work_flow.py` conserva el punto de entrada manual y ejecuta 19 regresiones aisladas vigentes de parsing/delegación y recolección atómica: éxito, fallo, rechazos y replay. El diagnóstico de skills usa `connect(seed_defaults=False)` y cierra Redis incluso ante errores. El sondeo de cobertura restaura el archivo renombrado también cuando falla la ejecución. La prueba del Snap permite cerrar su propio proceso desde el mismo perfil AppArmor cuando la señal externa se rechaza.

La validación incluyó muestras de los cuatro benchmarks con catálogos reales, tres con Redis descartable; fuentes temporales para los generadores y analizadores; y el Snap instalado con TLS, dos arranques, conservación de estado y configuración. `tests/operations/test_helper_contracts.py` mantiene las regresiones de estos contratos sin requerir una base de datos del operador.
