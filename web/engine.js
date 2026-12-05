/* Engine bridge.
 *
 * The site never prices anything in JavaScript. It talks to bondpricer.api.handle(route, json):
 *   - "server"  : POST api/<route> on `python -m bondpricer serve`
 *   - "browser" : the same Python package, run in this tab by Pyodide (CPython on WebAssembly),
 *                 used on the static GitHub Pages site where there is no server.
 * Add ?engine=browser to force the in-browser mode locally.
 */
const PYODIDE_VERSION = "0.27.7";
const PYODIDE_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

const Engine = {
  mode: null,
  ready: null,
  _handle: null,
  listeners: [],

  status(state, text) { this.listeners.forEach(fn => fn(state, text)); },

  init() {
    if (!this.ready) this.ready = this._init();
    return this.ready;
  },

  async _init() {
    const forced = new URLSearchParams(location.search).get("engine");
    if (forced !== "browser") {
      this.status("busy", "Connecting to engine…");
      try {
        const r = await fetch("api/health", { cache: "no-store" });
        if (r.ok && (await r.json()).ok) {
          this.mode = "server";
          this.status("ok", "Engine: Python (local server)");
          return;
        }
      } catch (_) { /* static hosting: fall through to Pyodide */ }
    }
    this.status("busy", "Loading Python engine in your browser…");
    try {
      await new Promise((res, rej) => {
        const s = document.createElement("script");
        s.src = PYODIDE_URL + "pyodide.js"; s.onload = res; s.onerror = () => rej(new Error("could not load Pyodide"));
        document.head.appendChild(s);
      });
      const py = await loadPyodide({ indexURL: PYODIDE_URL });
      this.status("busy", "Loading NumPy…");
      await py.loadPackage("numpy");
      const manifest = await (await fetch("engine/manifest.json", { cache: "no-store" })).json();
      const root = "/home/pyodide/bp";
      py.FS.mkdirTree(`${root}/src/bondpricer`);
      py.FS.mkdirTree(`${root}/data/sample`);
      this.status("busy", "Loading bondpricer…");
      await Promise.all([
        ...manifest.files.map(async f => py.FS.writeFile(`${root}/src/bondpricer/${f}`,
          await (await fetch(`engine/bondpricer/${f}`, { cache: "no-store" })).text())),
        ...manifest.data.map(async f => py.FS.writeFile(`${root}/data/sample/${f}`,
          await (await fetch(`data/sample/${f}`, { cache: "no-store" })).text())),
      ]);
      py.runPython(`
import sys
sys.path.insert(0, "${root}/src")
from pathlib import Path
import bondpricer.api as _api
_api.DATA_DIR = Path("${root}/data/sample")
`);
      this._handle = py.globals.get("_api").handle;
      this.mode = "browser";
      this.status("ok", "Engine: Python in your browser");
    } catch (e) {
      this.status("err", "Engine failed to load");
      throw e;
    }
  },

  async call(route, payload = {}) {
    await this.init();
    const t0 = performance.now();
    let out;
    if (this.mode === "server") {
      const r = await fetch(`api/${route}`, { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(payload) });
      out = await r.json();
    } else {
      out = JSON.parse(this._handle(route, JSON.stringify(payload)));
    }
    out._ms = performance.now() - t0;
    return out;
  },
};
