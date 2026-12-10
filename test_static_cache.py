"""(Dec 10) The dashboard's own files (fonts, scripts, pictures) are kept by the browser instead of being downloaded
again on every page: each address carries a short fingerprint of the file (?v=...), so a changed file gets a new
address and is never stale. Pages themselves are still never stored (no-store).

    python test_static_cache.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (signed in as b)

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


page = b.get("/dashboard/opendental/welland/problems")
html = page.get_data(as_text=True)
check("the page itself is still never stored", page.headers.get("Cache-Control") == "no-store")
urls = re.findall(r'(/dashboard/static/[^"\')\s]+)', html)
check("the page links its own files", len(urls) >= 5)
check("every one of them carries a fingerprint (?v=)", urls and all(re.search(r"\?v=[0-9a-f]{10}$", u) for u in urls))
for u in sorted(set(urls)):
    r = b.get(u)
    cc = r.headers.get("Cache-Control", "")
    check(f"kept by the browser for a year: {u.split('?')[0].rsplit('/', 1)[-1]}",
          r.status_code == 200 and "max-age=31536000" in cc and "immutable" in cc and "no-store" not in cc)
plain = b.get("/dashboard/static/ui.js")
check("the same file without a fingerprint isn't kept (an old link can't go stale)",
      plain.status_code == 200 and plain.headers.get("Cache-Control") == "no-store")
ui = [u for u in urls if "/ui.js?" in u][0]
path = os.path.join(HERE, "dashboard", "static", "ui.js")
before = os.path.getmtime(path)
from dashboard import app as _appmod  # noqa: E402
fp = ui.split("?v=")[1]
check("the fingerprint follows the file's content", fp == _appmod._static_fingerprint("ui.js"))
check("a different content gives a different fingerprint",
      _appmod._fingerprint_of(b"one") != _appmod._fingerprint_of(b"two"))

print()
print("all passed" if not failed else f"{failed} FAILED")
raise SystemExit(1 if failed else 0)
