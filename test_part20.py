"""A clinic's comment on one of its booking forms, received by Profound (Dec 3, part 20):  python test_part20.py
On the Online booking tab a clinic account can send a comment on each form ("Comment" under the form). Profound
admins see it on that form (with Mark as done) and in a "Comments from clinics" card on the Overview; the clinic sees
its comments with their state (Waiting for Profound / Done)."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001 with the form "emergency", clinic access open
from dashboard import comments  # noqa: E402

print("--- the comments store")
c1 = comments.add("bk100001", "emergency", "Emergency", "admin@clinic.com", "  Please add Saturdays.\r\nThanks  ")
check("a comment: its clinic, form, who, when (UTC), text (trimmed, line breaks kept), not done",
      c1["cid"] == "bk100001" and c1["form"] == "emergency" and c1["form_name"] == "Emergency"
      and c1["by"] == "admin@clinic.com" and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", c1["at"])
      and c1["text"] == "Please add Saturdays.\nThanks" and not c1.get("done_at") and c1["id"])
for bad in ("", "   ", "x" * 2001):
    try:
        comments.add("bk100001", "emergency", "Emergency", "a@b.c", bad)
        ok = False
    except ValueError:
        ok = True
    check(f"refused: {'empty' if not bad.strip() else 'over 2,000 characters'}", ok)
check("the clinic's comments, and the open ones of every clinic",
      [x["id"] for x in comments.for_clinic("bk100001")] == [c1["id"]] and comments.for_clinic("other") == []
      and [x["id"] for x in comments.open_all()] == [c1["id"]])
d = comments.done(c1["id"], "boss@profoundmarketing.com")
check("marked done: by whom and when; no longer open", d["done_by"] == "boss@profoundmarketing.com" and d["done_at"]
      and comments.open_all() == [] and comments.done("nope", "x") is None)
comments._write([])

print("--- a clinic admin sends one")
ca = login("admin@clinic.com")
pg = ca.get(base).get_data(as_text=True)
fc = forms_card(pg)
SEND = f"/dashboard/ghl_only/bk100001/booking/forms/emergency/comment"
check("each form: Comment, a box and 'Send to Profound'",
      re.search(r'<details class="fcomment[^"]*"[^>]*>\s*<summary[^>]*>[^<]*Comment', fc) is not None
      and 'name="comment_emergency"' in fc
      and re.search(rf'<button[^>]*formaction="{re.escape(SEND)}"[^>]*formnovalidate[^>]*>Send to Profound</button>', fc))
r = ca.post(SEND, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), comment_emergency="Can you add <b>Saturdays</b>?"))
saved = comments.for_clinic("bk100001")
check("sent: kept for Profound, back on the form", r.status_code == 302 and r.headers["Location"].endswith(
    "/dashboard/ghl_only/bk100001/booking?sent=emergency#form-emergency") and len(saved) == 1
      and saved[0]["text"] == "Can you add <b>Saturdays</b>?" and saved[0]["by"] == "admin@clinic.com")
pg = ca.get(base + "?sent=emergency").get_data(as_text=True)
fc = forms_card(pg)
check("the clinic sees 'Sent to Profound' and its comment, waiting (the text shown as text)",
      "Sent to Profound" in fc and "Can you add &lt;b&gt;Saturdays&lt;/b&gt;?" in fc and "<b>Saturdays" not in fc
      and "Waiting for Profound" in fc)
check("the clinic has no 'Mark as done'", "Mark as done" not in fc)
r = ca.post(SEND, data=dict(BASE_FORM, csrf=csrf_of(ca.get(base)), comment_emergency="   "))
check("an empty comment: refused on the page, nothing kept", r.status_code == 200
      and "Write your comment first" in r.get_data(as_text=True) and len(comments.for_clinic("bk100001")) == 1)
r = ca.post("/dashboard/ghl_only/bk100001/booking/forms/nope/comment",
            data=dict(csrf=csrf_of(ca.get(base)), comment_nope="x"))
check("a form that doesn't exist: 404", r.status_code == 404)
r = ca.post(f"/dashboard/ghl_only/bk100001/booking/comments/{saved[0]['id']}/done",
            data=dict(csrf=csrf_of(ca.get(base))))
check("a clinic can't mark a comment done (403)", r.status_code == 403 and not comments.for_clinic("bk100001")[0].get("done_at"))

print("--- Profound viewing as the clinic")
with a.session_transaction() as sess:
    sess["view_as"] = {"role": "clinic_admin", "clinic": "bk100001"}
fc = forms_card(a.get(base).get_data(as_text=True))
check("sees what the clinic sees (Comment, its comment)", 'name="comment_emergency"' in fc and "Waiting for Profound" in fc)
r = a.post(SEND, data=dict(BASE_FORM, csrf=csrf_of(a.get(base)), comment_emergency="from the preview"))
check("... but nothing is sent from a preview", len(comments.for_clinic("bk100001")) == 1
      and "nothing is saved or sent" in r.get_data(as_text=True))
with a.session_transaction() as sess:
    sess.pop("view_as", None)

print("--- Profound receives it")
ov = a.get("/dashboard/overview").get_data(as_text=True)
card = ov[ov.index("Comments from clinics"):] if "Comments from clinics" in ov else ""
check("the Overview: 'Comments from clinics' with the clinic, the form, who, the text and a link to the form",
      "Bright Smile" in card and "Emergency" in card and "admin@clinic.com" in card
      and "Can you add &lt;b&gt;Saturdays&lt;/b&gt;?" in card
      and 'href="/dashboard/ghl_only/bk100001/booking#form-emergency"' in card)
check("not on a clinic's own Overview", "Comments from clinics" not in ca.get("/dashboard/overview").get_data(as_text=True))
fc = forms_card(a.get(base).get_data(as_text=True))
DONE = f"/dashboard/ghl_only/bk100001/booking/comments/{saved[0]['id']}/done"
check("on the form: the comment, who sent it, and Mark as done (no comment box for Profound)",
      "Can you add &lt;b&gt;Saturdays&lt;/b&gt;?" in fc and "admin@clinic.com" in fc
      and re.search(rf'<button[^>]*formaction="{re.escape(DONE)}"[^>]*>Mark as done</button>', fc) is not None
      and 'name="comment_emergency"' not in fc)
r = a.post(DONE, data=dict(BASE_FORM, csrf=csrf_of(a.get(base))))
check("Mark as done: done, back on the form", r.status_code == 302 and r.headers["Location"].endswith("#form-emergency")
      and comments.for_clinic("bk100001")[0]["done_by"] == "boss@profoundmarketing.com")
check("the Overview card is gone (nothing open)", "Comments from clinics" not in a.get("/dashboard/overview").get_data(as_text=True))
fc = forms_card(ca.get(base).get_data(as_text=True))
check("the clinic sees it Done", re.search(r"Done", fc) is not None and "Waiting for Profound" not in fc)
check("the audit log has both", any("form comment" in json.dumps(e) for e in store.read_audit(50))
      and any("comment done" in json.dumps(e) for e in store.read_audit(50)))

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 20 TESTS PASSED")
