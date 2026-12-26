const assert = require('node:assert/strict');
const extract = require('markdown-link-extractor');
const markdown = [
  '[Manual](docs/README.md)',
  '![Icon](missing.png)',
  '<a href="https://example.com/?a=1&amp;b=2"><img src="badge.svg"></a>',
  '<script src="check.js"></script>',
  '<!-- <a href="ignore.html"> -->',
  '`[Code](ignore.md)`',
].join('\n\n');
assert.deepEqual(extract(markdown), [
  'docs/README.md', 'missing.png', 'https://example.com/?a=1&b=2', 'badge.svg', 'check.js',
]);
