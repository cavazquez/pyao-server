# CI y publicación en GitHub

Los PR y pushes a main/develop ejecutan Ruff, formato, ty, la suite de pytest con
cobertura mínima del 79%, integración con Redis descartable, recuperación,
metadatos de distribución y enlaces Markdown. El check `test` exige éxito de
todos esos grupos. No produce wheels, sdists ni Snaps en esos eventos.

`Seguridad y workflows` añade actionlint/ShellCheck y tests de las puertas de
release; revisa nuevas dependencias vulnerables en los PR y audita todas las
versiones de uv.lock, incluidas herramientas de desarrollo, con pip-audit.
Las revisiones programadas corren el 1 de diciembre de cada año a las 10:00 de Argentina (13:00 UTC). CodeQL y secret scanning siguen activos.
Dependabot revisa uv, Actions y el validador de enlaces npm sólo ese día. Para los enlaces, Node 24 instala las versiones fijadas con `npm ci`. La auditoría de npm rechaza alertas moderadas, altas y críticas.

## Crear una nueva entrega, cuando esté autorizada

1. Fusionar los commits de ambos proyectos, comprobar CI y usar la misma versión
   en pyproject.toml y project.godot. Crear el mismo tag `v<VERSION>` en los dos
   repositorios. Crear un tag no compila ni publica archivos automáticamente.
2. Ejecutar `CI` manualmente **sobre ese tag** con `build_packages=true` y
   `client_ref` igual al SHA completo del cliente. Si se omite, CI resuelve el tag
   homónimo del cliente o, al ejecutar sobre main, su último commit en main.
   Valida la instalación aislada y registra ambos commits en `dist/manifest.json`.
3. Ejecutar `Server Snap` manualmente **sobre el mismo tag** para amd64 y arm64.
   Los paquetes deben pasar instalación, TLS y reinicio con Redis descartable.
4. Ejecutar `Release GitHub` sobre main con tag, ID de CI e ID de Server Snap.
   No compila. Exige ejecuciones manuales completas del mismo commit fusionado,
   wheel instalado y validado, ambas arquitecturas, procedencia limpia, hashes
   y coincidencia exacta de ambos commits con los tags. Conserva los nombres
   instalables del backend.
5. Por defecto prepara un borrador con wheel, sdist, dos Snaps, manifiesto y
   SHA256SUMS. Descarga y verifica todos los assets. `publish=true` permite hacer
   pública la release nueva después de esa verificación. Completar los dos
   borradores y comparar `server_commit` y `client_commit` de ambos archivos
   `release-manifest.json` antes de publicarlos desde GitHub/CLI. Los recibos
   conservan el manifiesto y `SHA256SUMS`. No hay transacción atómica entre
   repositorios.

Los artefactos de compilación duran siete días. Un artefacto vencido requiere una
nueva compilación autorizada. Se rechazan commits, versiones, hashes o jobs que
no coincidan, y releases existentes; no se sobreescriben assets públicos. Un fallo
de subida deja un borrador para inspección y recuperación manual.

Las RC siguen siendo prereleases. GitHub no las devuelve en `/releases/latest`;
para una RC usar el enlace explícito del README o el listado de releases. Las
entregas estables sí actualizan latest al publicarse.

La Store se publica por el proceso coordinado de aceptación de ambos repositorios;
ninguno de estos workflows promueve automáticamente canales Snap.

## Reintentos de carga y verificación

`tools/github_release_upload.py stage` crea el borrador sin subir archivos en
bloque, carga cada asset por separado y descarga el conjunto final para verificar
tamaño y SHA256. Si ya existe un borrador parcial, verifica los archivos presentes
y sólo carga los faltantes. Un archivo diferente o extra bloquea la operación,
sin sobrescribirlo. Una release publicada sólo admite verificar sus bytes.

`--dry-run` valida las fuentes y describe los faltantes sin crear ni publicar.
`verify` comprueba una release existente; `publish` vuelve a verificarla antes de
hacerla pública. Los tres comandos usan `--directory`, `--tag`, `--version`,
`--commit`, `--repository` y admiten `--receipt`. Los workflows conservan sus
recibos JSON y no promueven canales Snap.

Es posible validar un candidato manualmente sobre main antes de crear el tag
final. Se registra y exige el SHA exacto de cada ejecución; ambos tags finales
deben apuntar a esos mismos commits fusionados antes de preparar los borradores.
Un reintento fallido de CI no requiere mover un tag ya publicado.
