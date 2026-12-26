// Adapter for markdown-link-extractor. Read URLs without running scripts or CSS selectors.
const { parse } = require('parse5');
const href = new Set(['a', 'area', 'link']);
const src = new Set(['audio', 'embed', 'iframe', 'input', 'img', 'javascript', 'script', 'source', 'track', 'video']);

module.exports = function extractLinks(html) {
  const nodes = [parse(html)];
  const links = [];
  while (nodes.length) {
    const node = nodes.pop();
    const attribute = href.has(node.tagName) ? 'href' : src.has(node.tagName) ? 'src' : null;
    if (attribute) {
      const url = node.attrs.find(attr => attr.name === attribute)?.value;
      if (url) links.push(url);
    }
    if (node.content) nodes.push(node.content);
    for (let i = (node.childNodes?.length ?? 0) - 1; i >= 0; i--) nodes.push(node.childNodes[i]);
  }
  return links;
};
