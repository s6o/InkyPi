"""Dev tool: drive the real Tallinn transport settings page in headless Chrome.

Serves the settings page and plugin API from a minimal Flask app (no device,
no refresh task), injects common.js + <scenario>.js, which click through the form
and write their findings into <pre id="ttp-result">, and prints that JSON.

usage (from the repo root, in a venv with the dev requirements):
  python src/plugins/tallinn_transport/tools/settings_ui/ui_check.py src <cache dir> fresh|prefill

<cache dir> is a TTPData cache (ttp.sqlite ...); an empty directory exercises the
first-run download. Needs Google Chrome in /Applications (macOS).
"""
import json, os, re, subprocess, sys, tempfile, threading
from werkzeug.serving import make_server

SRC, CACHE, SCENARIO = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, SRC)
from jinja2 import ChoiceLoader, FileSystemLoader
from blueprints.plugin import plugin_bp
from blueprints.playlist import playlist_bp
from plugins import plugin_registry
from plugins.tallinn_transport.tallinn_transport import TallinnTransport
from plugins.tallinn_transport.ttp_fetch import TTPData
from utils.web import InkyPiFlask

CONF = {"display_name": "Tallinn Transport", "id": "tallinn_transport", "class": "TallinnTransport"}
plugin = TallinnTransport(CONF)
plugin._data = TTPData(CACHE)
plugin_registry.PLUGIN_CLASSES["tallinn_transport"] = plugin
store = plugin._data.store

saved = None
if SCENARIO == "prefill":
    s1 = store.stops("bus", "1", "a-b")
    t1 = store.stops("tram", "T1", "b-a")
    saved = {"language": "et", "fontSize": "large",
             "transport[]": ["bus", "tram", "trol"], "route[]": ["1", "T1", "72"],
             "direction[]": ["a-b", "b-a", "a-b"],
             "fromStop[]": [s1[0]["id"], t1[2]["id"], "zzz-1"], "toStop[]": [s1[12]["id"], t1[8]["id"], "zzz-2"]}
    expected = {"from": [s1[0]["name"], t1[2]["name"]], "to": [s1[12]["name"], t1[8]["name"]]}
    print("expect", json.dumps(expected, ensure_ascii=False))


class Cfg:
    def get_plugin(self, pid):
        return CONF if pid == "tallinn_transport" else None
    def get_config(self, key, default=None):
        return {"tallinn_transport": saved} if key == "last_plugin_settings" and saved else default
    def get_playlist_manager(self):
        class M:
            def get_playlist_names(self): return ["Default"]
            def find_plugin(self, *a): return None
        return M()


app = InkyPiFlask("harness", root_path=SRC)
app.jinja_loader = ChoiceLoader([FileSystemLoader(os.path.join(SRC, "templates")), FileSystemLoader(os.path.join(SRC, "plugins"))])
app.register_blueprint(plugin_bp)
app.register_blueprint(playlist_bp)
app.config.update(DEVICE_CONFIG=Cfg())
TEST_JS = "".join(open(os.path.join(os.path.dirname(__file__), n)).read() for n in ("common.js", f"{SCENARIO}.js"))


@app.after_request
def inject(resp):
    if resp.mimetype == "text/html":
        html = resp.get_data(as_text=True).replace("</body>", f"<script>{TEST_JS}</script></body>")
        resp.set_data(html)
    return resp


server = make_server("127.0.0.1", 8765, app)
threading.Thread(target=server.serve_forever, daemon=True).start()
chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
out = subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + tempfile.mkdtemp(prefix="ttp-ui-"),
                      "--virtual-time-budget=20000", "--dump-dom", "http://127.0.0.1:8765/plugin/tallinn_transport"],
                     capture_output=True, text=True, timeout=90)
server.shutdown()
m = re.search(r'<pre id="ttp-result">(.*?)</pre>', out.stdout, re.S)
print(m.group(1) if m else "NO RESULT\n" + out.stdout[-3000:] + out.stderr[-2000:])
