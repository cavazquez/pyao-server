# Herramientas de enlaces de CI

La verificación usa Node 24. `npm ci --ignore-scripts` instala las versiones
fijadas en el archivo de bloqueo. `npm audit --audit-level=moderate` bloquea
alertas moderadas, altas y críticas. Dependabot sigue revisando este
manifiesto el 1 de diciembre de cada año.

El manifiesto fija `basic-ftp` 6.2.6 y `css-what` 8.1.0 para que `get-uri`,
`cheerio-select` y `css-select` también usen esas versiones. Retirar cada
sustitución cuando la cadena de dependencias resuelva una versión corregida
por sí misma. Tras actualizar, comprobar el árbol y los tres documentos desde
la raíz del servidor.

```sh
npm ci --ignore-scripts --prefix .github/link-check
npm audit --audit-level=moderate --prefix .github/link-check
npm ls basic-ftp css-what --prefix .github/link-check
for f in README.md Claude.md docs/README.md; do
  .github/link-check/node_modules/.bin/markdown-link-check -q -c .markdown-link-check.json "$f"
done
```
