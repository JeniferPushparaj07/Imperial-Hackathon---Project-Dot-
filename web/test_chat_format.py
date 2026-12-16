import shutil
import subprocess
from pathlib import Path

import pytest


def test_chat_emphasis_uses_text_nodes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to run the browser script test")

    html = Path(__file__).with_name("index.html").read_text()
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    setup = """
const assert = require('node:assert/strict');
const nodes = new Map();
function createElement(tag) {
  return {
    tag, children: [],
    addEventListener() {},
    append(child) { this.children.push(child); },
    replaceChildren() { this.children = []; },
  };
}
global.document = {
  createElement,
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, createElement(id));
    return nodes.get(id);
  },
};
global.fetch = () => new Promise(() => {});
"""
    assertions = """
const result = bubble('Total: **£10.50**, *<img src=x>*, <b>literal</b>.');
assert.equal(result.children[0], 'Total: ');
assert.equal(result.children[1].tag, 'strong');
assert.equal(result.children[1].textContent, '£10.50');
assert.equal(result.children[3].tag, 'em');
assert.equal(result.children[3].textContent, '<img src=x>');
assert.equal(result.children[4], ', <b>literal</b>.');
"""
    subprocess.run([node, "-"], input=setup + script + assertions, text=True, check=True)
