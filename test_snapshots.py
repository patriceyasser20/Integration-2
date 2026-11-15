"""Tests for snapshots.py and problems.py (no network): python test_snapshots.py"""
import json
import os
import sys
import tempfile
import types

os.chdir(tempfile.mkdtemp())
sys.modules.setdefault("config", types.SimpleNamespace(GHL_LOCATION_ID="LOC", GHL_PIPELINE_ID="P1", GHL_TIMEZONE=""))
import config  # noqa: E402
config.GHL_LOCATION_ID, config.GHL_PIPELINE_ID = "LOC", "P1"
import problems  # noqa: E402
import snapshots  # noqa: E402

STAGES = {"pipelines": [{"id": "P1", "stages": [{"id": "B", "name": "Booked", "position": 2},
                                               {"id": "L", "name": "Lead", "position": 1},
                                               {"id": "T", "name": "Treatment Started", "position": 3}]},
                        {"id": "OTHER", "stages": []}]}
BOARD = []


def fake_get(ghl, path, params):
    if path == "/opportunities/pipelines":
        return STAGES
    assert params["status"] == "all" and params["pipeline_id"] == "P1"
    page = int(params.get("page", 1))
    rows = BOARD[(page - 1) * 100: page * 100]
    return {"opportunities": rows, "meta": {"total": len(BOARD)}}


snapshots._get = fake_get
BOARD[:] = [{"id": f"c{i}", "pipelineStageId": "L", "status": "open", "monetaryValue": 0} for i in range(150)] + \
           [{"id": "w1", "pipelineStageId": "T", "status": "won", "monetaryValue": 1200.5}]
day1 = snapshots.take(None, day="2026-11-14")
assert day1["L"]["cards"] == 150 and day1["T"]["cards"] == 1 and day1["T"]["won"] == 1, day1
assert day1["T"]["value_won"] == 1200.5 and day1["T"]["value_open"] == 0 and day1["L"]["open"] == 150
d = json.load(open("pipeline_daily.json"))
assert [s["name"] for s in d["stages"]] == ["Lead", "Booked", "Treatment Started"]
assert d["moves"]["2026-11-14"] == {} and d["new"]["2026-11-14"] == 0          # first day: nothing to compare
BOARD[0]["pipelineStageId"] = "B"; BOARD[1]["pipelineStageId"] = "B"; BOARD[2]["pipelineStageId"] = "T"
BOARD.append({"id": "n1", "pipelineStageId": "L", "status": "open"})
snapshots.take(None, day="2026-11-15")
d = json.load(open("pipeline_daily.json"))
assert d["moves"]["2026-11-15"] == {"L>B": 2, "L>T": 1} and d["new"]["2026-11-15"] == 1, d["moves"]
assert "c0" not in open("pipeline_daily.json").read()                              # no card ids in the counts file
# a later count the same day: still compared with the end of the day before, today's counts replaced
BOARD[3]["pipelineStageId"] = "T"; BOARD[3]["monetaryValue"] = 100
snapshots.take(None, day="2026-11-15")
d = json.load(open("pipeline_daily.json"))
assert d["moves"]["2026-11-15"] == {"L>B": 2, "L>T": 2} and d["new"]["2026-11-15"] == 1, d["moves"]
assert d["days"]["2026-11-15"]["T"]["cards"] == 3 and d["days"]["2026-11-15"]["T"]["value"] == 1300.5
assert d["taken"]["2026-11-15"]["cards"] == 152 and d["taken"]["2026-11-15"]["ghl_total"] == 152
# next day: the base becomes the last count of the 15th
snapshots.take(None, day="2026-11-16")
assert json.load(open("pipeline_daily.json"))["moves"]["2026-11-16"] == {}
print("ok  snapshots: cards per column (replaced each hour), moves and new cards since the end of the day before, 100+ cards paged")

problems.record("no_details", "No phone and no email", key="no_details:5", patient={"pat_num": 5, "name": "A B"})
problems.record("no_details", "No phone and no email", key="no_details:5", patient={"pat_num": 5, "name": "A B"})
problems.record("failed", "od_apt 7: boom", key="failed:od_apt:7")
p = json.load(open("problems.json"))
assert p["no_details:5"]["count"] == 2 and p["no_details:5"]["patient"]["name"] == "A B" and len(p) == 2
problems.resolve("no_details:5")
assert list(json.load(open("problems.json"))) == ["failed:od_apt:7"]
print("ok  problems: one entry per problem with a count; resolved ones go away")
# change-driven: every card call the sync makes marks the pipeline as changed
class FakeGHL:
    def create_opportunity(self, *a, **kw): return {"id": "x"}
    def update_opportunity(self, *a, **kw): return {}
    def update_opportunity_status(self, *a, **kw): return {}
    def delete_opportunity(self, *a, **kw): return {}
    def get_contact(self, *a, **kw): return {}
snapshots.watch(FakeGHL); snapshots.watch(FakeGHL)          # twice: wrapped only once
for call in ("create_opportunity", "update_opportunity", "update_opportunity_status", "delete_opportunity"):
    snapshots._changed.clear()
    assert getattr(FakeGHL(), call)("c1") is not None and snapshots._changed.is_set(), call
snapshots._changed.clear(); FakeGHL().get_contact("c1")
assert not snapshots._changed.is_set()                      # reading isn't a change
assert FakeGHL.create_opportunity.__name__ == "create_opportunity"
print("ok  a count is triggered by every card change the sync makes, not by reads")
print("\nALL SNAPSHOT TESTS PASSED")
