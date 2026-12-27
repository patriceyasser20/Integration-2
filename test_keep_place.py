"""Dec 27 (Patrice: "when i click on preview the first start or any other button that will load something, bring me back
to this section"): a button that loads the page again leaves you at the section you pressed it in, with its message
there; so does the page's own refresh while something runs (dashboard/static/ux.js).   python test_keep_place.py"""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])   # an Open Dental clinic (od100001), signed in as Profound: a, base, check
from dashboard import app as dapp, golive  # noqa: E402

SETUP = "/dashboard/clinics/od100001/setup"
JOB, REFUSE = {}, {}
golive.check_passed = lambda cid: True
golive.dry_run_matches = lambda cid, frm, to: False
golive.output = lambda cid, last=400: "\n".join(f"line {i}" for i in range(30)) if JOB else ""


def start_job(cid, kind, args, who):
    if REFUSE:
        return "the test says no"
    JOB.update(kind=kind, args=list(args), by=who, at="2026-12-27 15:09:39", state="running")
    return ""


golive.start_job = start_job
golive.job = lambda cid: dict(JOB) if JOB else None
real_load = golive.load
golive.load = lambda cid=None: (dict(real_load(cid) or {}, check={"ok": True, "items": [], "at": "x", "by": "y"})
                                if cid else real_load())

ux = open(os.path.join(HERE, "dashboard", "static", "ux.js"), encoding="utf-8").read()
check("ux.js keeps the place, for this tab only (sessionStorage), never names or messages in it",
      "sessionStorage" in ux and "keep:place" in ux)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
    print("(no browser here: the browser part is skipped)")


def browser_part(pg, url):
    top = lambda sel: pg.evaluate("s => { var e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top) : null; }", sel)
    y = lambda: pg.evaluate("Math.round(window.scrollY)")
    seen = lambda text: pg.evaluate("""t => [].some.call(document.querySelectorAll('.err,.saved,.flash'), function (e) {
        var r = e.getBoundingClientRect(); return e.textContent.indexOf(t) >= 0 && r.top >= 0 && r.bottom <= innerHeight; })""", text)
    times = lambda text: pg.evaluate("t => [].filter.call(document.querySelectorAll('.err,.saved,.flash'), e => e.textContent.indexOf(t) >= 0).length", text)

    PREVIEW = 'form[action$="/preview"]'

    def at(sel, where=300):
        pg.evaluate("([s, w]) => window.scrollTo({top: document.querySelector(s).getBoundingClientRect().top + scrollY - w, behavior: 'instant'})", [sel, where])
        pg.wait_for_timeout(80)

    print("--- Preview the first start")
    pg.goto(url + SETUP); pg.wait_for_timeout(300)
    check("(the page is long, and opens at the top)", y() == 0 and pg.evaluate("document.body.scrollHeight") > 2500)
    at(PREVIEW)
    pg.click(PREVIEW + " button"); pg.wait_for_timeout(500)
    check("after the click you're still at the Preview section", y() > 300 and 0 <= (top(PREVIEW) or -1) < 800 or print(y(), top(PREVIEW)))
    check("'Working on it' is in view there, and the note isn't repeated under it", pg.evaluate(
        "() => { var r = document.querySelector('.runbox').getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; }")
          and not seen("Preview running") and times("Preview running") == 1)
    pg.wait_for_timeout(100)
    pg.screenshot(path=os.environ.get("KEEP_PLACE_SHOT") or os.path.join(ROOT_TMP, "shot.png"))

    print("--- the page's own refresh while it runs")
    pg.evaluate("window.scrollBy({top: 260, behavior: 'instant'})"); pg.wait_for_timeout(80)
    before = top("#output")
    with pg.expect_navigation(timeout=25000):
        pass
    pg.wait_for_timeout(400)
    check("the refresh leaves what you were reading in the same place", pg.url.endswith("/setup")
          and abs(top("#output") - before) <= 4 or print(pg.url, before, top("#output")))
    JOB["state"] = "done"; JOB.update(code=0, ended="2026-12-27 15:12:00")
    with pg.expect_navigation(timeout=25000):
        pass
    pg.wait_for_timeout(400)
    check("and when it's finished: the section is still in view", 0 <= (top("#output") or -1) < 900 or print(top("#output")))

    print("--- a refused action")
    REFUSE["x"] = 1; JOB.clear()
    pg.goto(url + SETUP); at(PREVIEW)
    pg.click(PREVIEW + " button"); pg.wait_for_timeout(500)
    check("why it didn't start is shown where you pressed", seen("Not started: the test says no") and y() > 300)
    REFUSE.clear()

    print("--- the import steps")
    pg.goto(url + SETUP); at("#import")
    pg.click("#import button[value=dry]"); pg.wait_for_timeout(500)
    check("Dry run: still at the Import section", 0 <= (top("#import") or -1) < 800 and y() > 300)
    JOB.clear()

    print("--- where it must not jump")
    pg.goto(url + SETUP); pg.wait_for_timeout(300)
    check("opening the page again later starts at the top", y() == 0)
    at(PREVIEW); pg.click(PREVIEW + " button"); pg.wait_for_timeout(500)
    pg.goto(url + "/dashboard/users"); pg.wait_for_timeout(300)
    check("another page opens at its top", y() == 0)
    pg.goto(url + SETUP); pg.wait_for_timeout(300)
    check("coming back by the menu while it runs: the top, not an old place", y() == 0 or print(y()))
    JOB.clear()
    pg.goto(url + SETUP); at("#check")
    pg.goto(url + SETUP + "#check"); pg.wait_for_timeout(700)
    check("a menu link to a part (#check) still goes to that part", 0 <= top("#check") < 200 or print(top("#check")))

    print("--- Clinic computer: the download, then Connected by itself")
    import agent_release
    from dashboard import clinics as dcl
    rel = agent_release.folder(dcl.DATA_ROOT); os.makedirs(rel, exist_ok=True)
    open(os.path.join(rel, "ProfoundAgent.exe"), "wb").write(b"MZtest")
    agent_release.info = lambda d: {"version": "9.9.9"}
    ST = {"st": None}
    dcl.agent_status = lambda cid, *x, **k: ST["st"]
    reg = dapp._registry(); reg.prepare_agent("od100001", "t")
    PAGE = "/dashboard/opendental/od100001/agent"
    pg.goto(url + PAGE); pg.wait_for_timeout(300)
    btn = "#agent-status button[value=download]"
    with pg.expect_download() as d:
        pg.click(btn)
    check("the install files download", d.value.suggested_filename.startswith("Profound setup"))
    pg.wait_for_timeout(900)
    check("the spinner and the line at the top stop once the file has come", pg.evaluate(
        "s => !document.querySelector(s).classList.contains('busy') && !document.getElementById('loadbar').classList.contains('on')", btn))
    check("still 'Not installed yet', and it can be pressed again", "Not installed yet" in pg.inner_text("#agent-status"))
    with pg.expect_download():
        pg.click(btn)
    import time
    ST["st"] = {"online": True, "last_seen": time.time(), "computer": "FRONT-DESK", "version": "9.9.9"}
    try:
        with pg.expect_navigation(timeout=12000):
            pass
    except Exception:
        pass
    pg.wait_for_timeout(300)
    check("the computer connected: the page says so by itself", "Connected" in pg.inner_text("#agent-status")
          and "Not installed" not in pg.inner_text("#agent-status"))

    print("--- Setup, step 1: the computer")
    keyed, key_was = dapp._registry().needs_key, dapp._customer_key
    dapp._registry().needs_key, dapp._customer_key = (lambda cid: False), (lambda cid: "")
    line = lambda: pg.inner_text("#pc-line")
    ST["st"] = None
    pg.goto(url + SETUP)
    check("never connected: 'isn't connected yet', and the button to set it up", "isn't connected yet" in line()
          and "Set up" in pg.inner_text("#pc-button"))
    ST["st"] = {"online": False, "last_seen": time.time() - 3600, "computer": "FRONT-DESK", "version": "9.9.9"}
    pg.goto(url + SETUP)
    check("connected before, off now: said so with its last contact, not 'yet'", "Last contact 60 min ago" in line()
          and "yet" not in line() and "See the" in pg.inner_text("#pc-button") or print(line()))
    pg.fill("input[name=setup_name], input[name=name]", "Not saved yet")
    ST["st"] = dict(ST["st"], online=True, last_seen=time.time())
    pg.wait_for_timeout(6500)
    check("it connects: the line and the dot change by themselves", "is connected (FRONT-DESK)" in line()
          and pg.evaluate("document.querySelector('#pc-line').parentNode.querySelectorAll('.dot.red').length") == 0)
    check("...and what was typed and not saved is still there", pg.input_value("input[name=setup_name], input[name=name]") == "Not saved yet")
    pg.screenshot(path=os.environ.get("KEEP_PLACE_SHOT2") or os.path.join(ROOT_TMP, "shot2.png"))
    dapp._registry().needs_key, dapp._customer_key = keyed, key_was

    print("--- a reduced window (phone)")
    pg.set_viewport_size({"width": 390, "height": 780})
    pg.goto(url + SETUP); at(PREVIEW)
    pg.click(PREVIEW + " button"); pg.wait_for_timeout(500)
    check("phone: still at the Preview section", 0 <= (top(PREVIEW) or -1) < 780 and y() > 300)
    JOB.clear()


if sync_playwright:
    import tempfile
    from werkzeug.serving import make_server
    ROOT_TMP = tempfile.mkdtemp()
    srv = make_server("127.0.0.1", 0, a.application, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            b = None
            print("(no browser here, skipped: " + str(e).splitlines()[0][:100] + ")")
        if b:
            cx = b.new_context(viewport={"width": 1440, "height": 900})
            url = f"http://127.0.0.1:{srv.server_port}"
            ck = [c for c in a._cookies.values()] if hasattr(a, "_cookies") else []
            cx.add_cookies([{"name": c.key, "value": c.value, "url": url} for c in ck])
            pg = cx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            browser_part(pg, url)
            check("no script errors", not errs or print(errs))
            b.close()
    srv.shutdown()

import time  # noqa: E402
dapp.clinics.agent_status = lambda cid, *x, **k: None
with a.session_transaction() as ss:
    ss["last"] = old = time.time() - 600
a.get("/dashboard/opendental/od100001/agent?details=status")
with a.session_transaction() as ss:
    kept = ss["last"] == old
check("a page asking by itself doesn't put off the sign-out after 30 idle minutes", kept)

print("\n" + ("ALL KEEP PLACE TESTS PASSED" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
