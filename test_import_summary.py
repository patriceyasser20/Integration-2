"""The import's output as a plain summary of what will happen (Dec 17, Patrice: "fix and show a proper summary, not
technical, on what will happen exactly"):  python test_import_summary.py
dashboard/output_view.import_summary(job, text): a title in words, one sentence of what applying does, then the
patients grouped by what happens to them in GHL, what needs a person, and what was only looked at. No ids, settings or
script words; the contacts to check open in GHL."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from dashboard import output_view  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


DRY = """[2026-12-17 05:07:25] GHL sign-in: using the Connect GHL token (renewed by itself).
Clinic "od230196"   GHL location HbEcv6yEQtfVJEqIf7rJ   Open Dental   appointments 2025-12-17 to 2026-12-17   DRY RUN
Pipeline jP4RghpAO5NLpTaNLOZ3 (12 stages)   card date field -   Patient Created fields -
75 real appointment(s) for 68 patient(s).

19 patient(s) linked by the sync, 0 by the contacts import.

Finding the first appointment of 61 patient(s) ...
  first appointment, by year: 2026: 59
  1 lead card(s) came AFTER the patient's first appointment (already a patient): treated as direct patients, not marketing wins
Reading their visits from their first appointment up to 2026-12-17: the TOTAL goes on the card, what they spent from 2025-12-17 picks the column ...
  1 of these patients have an UPCOMING appointment (from today on).
Checking for a card on ANOTHER contact with the same name (reading every card and contact) ...
  2 patient(s): another contact with the same name has a card (contact -> contact with the card), first 30:
    (new)  ->  NleuhzaRMS4TeuPJx8oT
    (new)  ->  bQ2YbZx8F3PCfIZcGnOa

     59  card already in GHL: left exactly as it is
      6  patient has no phone and no email: not imported
      2  another contact with the same name already has a card: no card made, check by hand
      1  record marked as a duplicate in the practice system ("_dup"): skipped
  'Existing Patient' box: ticked on 0 direct patients' card(s); cleared on 0 lead card(s)

Would act on 0 patient(s). Nothing was changed. Add --apply to do it.
"""
JOB = {"kind": "import", "args": ["--from", "2025-12-17", "--to", "2026-12-17"], "state": "done", "code": 0}

v = output_view.import_summary(JOB, DRY)
flat = repr(v)
check("title in words: the dates, and that it was a dry run",
      v["title"] == "Import past appointments: Dec 17, 2025 to Dec 17, 2026" and v["mode"] == "Dry run")
check("the headline says nothing changed, and what applying would do (here: nothing)",
      v["headline"] == "Nothing was changed. Applying it now would change nothing in GHL." and v["acts"] == 0)
check("what it looked at, in words", [x["text"] for x in v["looked"]] == [
      "75 appointments of 68 patients, Dec 17, 2025 to Dec 17, 2026",
      "19 of them were already linked to GHL by the sync",
      "1 has an upcoming appointment"])
groups = {g["key"]: g for g in v["groups"]}
check("left as they are: the patients who already have a card", [(i["n"], i["text"]) for i in groups["left"]["items"]] == [
      (59, "already have a card in GHL. Their card is left exactly as it is.")])
check("needs you: no phone/email, and a same-name contact with a card (each one opens in GHL)",
      [(i["n"], i["text"]) for i in groups["you"]["items"]] == [
          (6, "have no phone and no email in Open Dental, so they can't be added to GHL. Add a phone or email in "
              "Open Dental, then run it again."),
          (2, "have no contact yet, but another GHL contact with the same name already has a card. No card is made: "
              "check if it's the same person.")]
      and groups["you"]["items"][1]["links"] == [
          ("Contact 1", "https://app.gohighlevel.com/v2/location/HbEcv6yEQtfVJEqIf7rJ/contacts/detail/NleuhzaRMS4TeuPJx8oT"),
          ("Contact 2", "https://app.gohighlevel.com/v2/location/HbEcv6yEQtfVJEqIf7rJ/contacts/detail/bQ2YbZx8F3PCfIZcGnOa")])
check("skipped: the duplicates marked in Open Dental", [(i["n"], i["text"]) for i in groups["skip"]["items"]] == [
      (1, "is marked as a duplicate in Open Dental (_dup). Skipped.")])
check("no 'will change' group when nothing changes; the box line left out at 0", "change" not in groups
      and "box" not in flat.lower())
check("good to know: the lead card made after a first visit", [x["text"] for x in v["notes"]] == [
      "1 patient got a lead card after they were already a patient: counted as the clinic's own patient, "
      "not a marketing win."])
check("nothing technical left: no ids, settings, script words or 'first appointment, by year'",
      not any(w in flat for w in ("jP4Rgh", "od230196", "--apply", "DRY RUN", "_cfg", "by year", "Pipeline ",
                                  "Finding", "Reading their visits", "(new)")))
check("each group says what it is", groups["left"]["title"] == "Left as they are" and groups["you"]["title"] ==
      "Needs you" and groups["skip"]["title"] == "Skipped")

CHANGE = DRY.replace("""     59  card already in GHL: left exactly as it is
""", """     40  card already in GHL: left exactly as it is
     12  new contact + card
      5  came through us: new card in Treatment Started
      2  came to the clinic directly: new card in Existing Patient
      1  card only in another pipeline: left
""").replace("Would act on 0 patient(s).", "Would act on 19 patient(s).").replace(
    "ticked on 0 direct patients' card(s)", "ticked on 14 direct patients' card(s)")
v = output_view.import_summary(JOB, CHANGE)
groups = {g["key"]: g for g in v["groups"]}
check("patients that change: the headline counts them", v["headline"] ==
      "Nothing was changed. Applying it would change 19 patients in GHL (below).")
check("will change: each kind of change in words, biggest first", [(i["n"], i["text"]) for i in groups["change"]["items"]] == [
      (12, "aren't in GHL yet: a contact and a card in Existing Patient are made for each."),
      (5, "came through your marketing and had a visit: they get a card in Treatment Started with what they spent."),
      (2, "came to the clinic directly: they get a card in Existing Patient.")]
      and groups["change"]["title"] == "Will change in GHL")
check("a card in another pipeline: left as it is (one patient: 'has')", (1, "has a card in another pipeline. It's left as it is.") in [
      (i["n"], i["text"]) for i in groups["left"]["items"]])
check("the 'Existing Patient' box, when it's ticked on some", "The 'Existing Patient' box is ticked on 14 cards." in [
      x["text"] for x in v["notes"]])
check("the change group comes first", v["groups"][0]["key"] == "change")

TEST = CHANGE.replace("Would act on 19 patient(s). Nothing was changed. Add --apply to do it.\n", """  --limit: contact (new): [D] new contact + card | NEW card in Existing Patient, value 0.00
  --limit: contact Xy12AbCdEf: [A] came through us: new card in Treatment Started | NEW card in Treatment Started, value 420.00
  --limit: contact Zz98QwErTy: [D] came to the clinic directly: new card in Existing Patient | NEW card in Existing Patient, value 0.00

      1  contacts created
      3  cards created (Existing Patient)
Check those in GHL, then run again without --limit (nothing already done is done twice).
""").replace("DRY RUN", "APPLY")
v = output_view.import_summary({"kind": "import", "args": ["--from", "2025-12-17", "--to", "2026-12-17", "--apply", "--limit", "3"],
                                "state": "done", "code": 0}, TEST)
check("test on 3: says it, and what was done", v["mode"] == "Test on 3 patients" and v["headline"] ==
      "Done for 3 patients. Check them in GHL; if they look right, apply it to everyone (nothing done is done twice).")
check("...the 3 patients, each with what happened and a link when it has a contact", v["tested"] == [
      {"text": "New contact and a card in Existing Patient", "link": None},
      {"text": "Came through your marketing: a card in Treatment Started, $420.00",
       "link": "https://app.gohighlevel.com/v2/location/HbEcv6yEQtfVJEqIf7rJ/contacts/detail/Xy12AbCdEf"},
      {"text": "Came to the clinic directly: a card in Existing Patient",
       "link": "https://app.gohighlevel.com/v2/location/HbEcv6yEQtfVJEqIf7rJ/contacts/detail/Zz98QwErTy"}])
check("...what was done, counted", v["done"] == [(1, "contacts created"), (3, "cards created in Existing Patient")])

APPLIED = CHANGE.replace("Would act on 19 patient(s). Nothing was changed. Add --apply to do it.\n", """  ... 50/19

     12  contacts created
     14  cards created (Existing Patient)
      5  cards created (Treatment Started)
      1  failed
  FAILED patient #7 (new contact + card): 422 {"message":"phone invalid"}
""").replace("DRY RUN", "APPLY")
v = output_view.import_summary({"kind": "import", "args": ["--from", "2025-12-17", "--to", "2026-12-17", "--apply"],
                                "state": "done", "code": 1}, APPLIED)
check("applied to everyone: says so, with what was done", v["mode"] == "Applied to everyone" and v["done"] == [
      (12, "contacts created"), (14, "cards created in Existing Patient"), (5, "cards created in Treatment Started"),
      (1, "couldn't be done")])
check("...a failure is said in words (GHL's reason), and the run can be repeated",
      v["headline"] == "Done, with 1 patient that couldn't be done (below). Running it again only does what's missing."
      and v["problems"] == ["One patient couldn't be added: GHL said the phone number isn't valid."])

RUNNING = DRY.split("Checking for a card")[0]
v = output_view.import_summary(dict(JOB, state="running"), RUNNING)
check("while it runs: no headline yet, what it's doing in words", v["headline"] == "" and v["step"] ==
      "Working out what each patient needs…")
check("no output yet: empty, no crash", output_view.import_summary(JOB, "")["groups"] == [])
check("an unknown line from a newer import isn't lost: shown as is under Good to know",
      "something new: 3" in [x["text"] for x in output_view.import_summary(JOB, DRY.replace(
          "Would act on", "      3  something new\nWould act on"))["notes"]] or
      (3, "something new") in [(i["n"], i["text"]) for g in output_view.import_summary(JOB, DRY.replace(
          "Would act on", "      3  something new\nWould act on"))["groups"] for i in g["items"]])

print("--- the page")
TPL = open(os.path.join(HERE, "dashboard", "templates", "_job_output.html"), encoding="utf-8").read()
check("the import's card uses the summary (title, mode, headline, groups), the log still under 'Show the full log'",
      "gl_view.kind == 'import'" in TPL and "{{ ov.title }}" in TPL and "{{ ov.headline }}" in TPL
      and "ov.groups" in TPL and "Show the full log" in TPL)
APP = open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read()
check("view(): an import job gets the import summary; a preview keeps its sections",
      output_view.view(JOB, DRY)["kind"] == "import" and output_view.view({"kind": "preview"}, "A. X\n  3  y")["kind"] == "preview")
check("both pages build it from the job", APP.count("output_view.view(golive.job(cid), golive.output(cid))") == 2)

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
