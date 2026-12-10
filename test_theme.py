"""The Moru A look (Dec 2):  python test_theme.py
Outfit served from the dashboard itself (no outside font site: the security policy allows only 'self'); a light and a
dark theme, following the computer until someone picks one with the sun/moon button (remembered in that browser,
applied before the page draws); pill tabs and buttons; the account pill; phone layout rules kept."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss@profound.ca signed in as b)

page = b.get("/dashboard/opendental/welland/problems").get_data(as_text=True)
head = page.split("</head>")[0]
css = head.split("<style>")[1].split("</style>")[0]
assert re.search(r'<script src="/dashboard/static/theme\.js(\?v=[0-9a-f]{10})?"></script>', head), "the theme is applied before the page draws"
assert head.index("theme.js") < head.index("<style>")
for w in (400, 500, 600):
    assert f"/dashboard/static/fonts/outfit-latin-{w}-normal.woff2" in css, w
    r = b.get(f"/dashboard/static/fonts/outfit-latin-{w}-normal.woff2")
    assert r.status_code == 200 and len(r.data) > 5000, w
assert "fonts.googleapis" not in page and "fontshare" not in page and "Outfit" in css
assert ":root[data-theme=dark]" in css and re.search(r"prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=light\]\)", css)
light = re.search(r":root\{([^}]*)\}", css).group(1)
for tok in ("--bg:#e9eef2", "--panel:#fff", "--ink:#13202a", "--ice:#74c2ea", "--btn:#13202a"):
    assert tok in light, tok
dark = css.split(":root[data-theme=dark]{")[1].split("}")[0]
assert "--btn:#74c2ea" in dark and "--btn-ink:#13202a" in dark and "--bg:#0e171e" in dark
print("ok  look: Outfit from our own server; light tokens (Moru A) and a dark theme")

btn = re.search(r'<button[^>]*data-theme-toggle[^>]*>', page)
assert btn and 'type="button"' in btn.group(0) and "aria-label=" in btn.group(0)
acc = page.split('class="account')[1].split("</summary>")[0]
assert 'class="avatar"' in acc and ">B<" in acc
tabs = page.split('class="tabs"')[1].split("</nav>")[0]
assert re.search(r"\.tabs a\{[^}]*border-radius:999px", css) and re.search(r"\.tabs a\.on[^{]*\{[^}]*background:var\(--btn\)", css)
assert "@media (max-width:760px)" in css and "nav.side{position:fixed" in css     # the phone drawer stays
print("ok  sun/moon button, account pill with initial, pill tabs; phone drawer kept")

# the scripts: theme.js picks the saved theme before drawing; ui.js flips and remembers it
theme = open(os.path.join(HERE, "dashboard", "static", "theme.js"), encoding="utf-8").read()
ui = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
js = r"""
var store = {}, attrs = {}, labels = [];
var localStorage = { getItem: function (k) { return k in store ? store[k] : null; }, setItem: function (k, v) { store[k] = String(v); } };
var root = { setAttribute: function (k, v) { attrs[k] = v; }, getAttribute: function (k) { return k in attrs ? attrs[k] : null; },
             removeAttribute: function (k) { delete attrs[k]; } };
var handlers = [], btn = { setAttribute: function (k, v) { if (k === "aria-label") labels.push(v); },
                           addEventListener: function (e, f) { if (e === "click") handlers.push(f); } };
var window = { matchMedia: function () { return { matches: false }; } };
var document = { documentElement: root, querySelectorAll: function (q) { return q === "[data-theme-toggle]" ? [btn] : []; },
                 querySelector: function () { return null; }, getElementById: function () { return null; }, addEventListener: function () {}, body: { classList: { add: function () {}, remove: function () {}, toggle: function () {} } } };
eval(%s);
var none = attrs["data-theme"] === undefined;
store["pc-theme"] = "dark"; eval(%s);
var saved = attrs["data-theme"] === "dark";
attrs = {}; store = {}; labels = []; handlers = [];
eval(%s);
handlers.forEach(function (f) { f(); });
var flipped = attrs["data-theme"] === "dark" && store["pc-theme"] === "dark" && labels[labels.length - 1] === "Switch to light mode";
handlers.forEach(function (f) { f(); });
var back = attrs["data-theme"] === "light" && store["pc-theme"] === "light";
console.log(JSON.stringify({ none: none, saved: saved, flipped: flipped, back: back }));
""" % (json.dumps(theme), json.dumps(theme), json.dumps(ui))
res = subprocess.run(["node", "-e", js], capture_output=True, text=True)
assert res.returncode == 0, res.stderr[-800:]
assert json.loads(res.stdout.strip().splitlines()[-1]) == {"none": True, "saved": True, "flipped": True, "back": True}, res.stdout
print("ok  theme: follows the computer until picked; the button flips light/dark and remembers it")
print("\nALL THEME TESTS PASSED")
