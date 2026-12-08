"""The interface size row on the Settings & Info page: shown only with the desktop window's bridge."""

from pathlib import Path
import shutil
import subprocess
import unittest

HTML = (Path(__file__).resolve().parents[1] / "src" / "shp_ai_fill" / "ui" / "index.html").read_text(encoding="utf-8")


class InterfaceZoomPageTests(unittest.TestCase):
    def test_row_sits_in_the_appearance_card_hidden_by_default(self):
        card = HTML.split("<h2>Appearance</h2>", 1)[1].split("</section>", 1)[0]
        self.assertIn('<div class="row" id="zoomRow" hidden>', card)
        self.assertIn('<select id="zoomSelect"></select>', card)
        self.assertIn("Ctrl + minus and Ctrl + plus", card)

    @unittest.skipUnless(shutil.which("node"), "Node.js is unavailable")
    def test_interface_size_shows_only_with_the_desktop_bridge(self):
        code = "function desktopApi(method) {" + HTML.split("function desktopApi(method) {", 1)[1].split(
            "window.addEventListener('pywebviewready', initZoom);", 1)[0]
        script = r"""
const assert = require('node:assert/strict');
const option = () => ({value:'', textContent:''});
const document = {createElement: option};
const nodes = {zoomRow:{hidden:true}, zoomHint:{textContent:'browser'},
  zoomSelect:{value:'', options:[], replaceChildren(...o){ this.options = o; }}};
const $ = id => nodes[id];
let status = null; const setStatus = (text, error) => { status = [text, error]; };
var window = {top:{}};
""" + code + r"""
(async () => {
  await initZoom();
  assert.equal(nodes.zoomRow.hidden, true, 'no bridge: the row stays hidden');
  assert.equal(nodes.zoomHint.textContent, 'browser');
  const calls = [];
  window.top.pywebview = {api:{get_zoom: async () => ({zoom:0.9, levels:[0.8, 0.9, 1, 1.1, 1.25]}),
                               set_zoom: async level => { calls.push(level); return level; }}};
  await initZoom();
  assert.equal(nodes.zoomRow.hidden, false);
  assert.deepEqual(nodes.zoomSelect.options.map(o => o.textContent), ['80%', '90%', '100%', '110%', '125%']);
  assert.equal(nodes.zoomSelect.value, '0.9');
  nodes.zoomSelect.value = '1.1';
  await nodes.zoomSelect.onchange();
  assert.deepEqual(calls, [1.1]);
  assert.equal(nodes.zoomSelect.value, '1.1');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
