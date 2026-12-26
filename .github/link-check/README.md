# Herramientas de enlaces de CI

La verificación usa Node 24. `npm ci --ignore-scripts` instala las versiones
fijadas en el archivo de bloqueo. `npm audit --audit-level=moderate` bloquea
alertas moderadas, altas y críticas. Dependabot sigue revisando este
manifiesto el 1 de diciembre de cada año.

El manifiesto fija `basic-ftp` para `get-uri`. El adaptador local
`html-link-extractor` lee los atributos de enlaces y recursos con `parse5`.
Evita la cadena de selectores que requiere una versión vulnerable de
`domutils` y es incompatible con la API corregida. Revisar la sustitución
cuando el extractor original soporte las versiones corregidas.
Tras actualizar, comprobar el árbol y los tres documentos desde la raíz del servidor.

```sh
npm ci --ignore-scripts --prefix .github/link-check
npm audit --audit-level=moderate --prefix .github/link-check
npm ls basic-ftp html-link-extractor parse5 --prefix .github/link-check
node .github/link-check/test.cjs
for f in README.md Claude.md docs/README.md; do
  .github/link-check/node_modules/.bin/markdown-link-check -q -c .markdown-link-check.json "$f"
done
```
