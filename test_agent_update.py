"""Clinic computers update themselves (Dec 15): Profound uploads ProfoundAgent-<version>.exe on the dashboard's Clinic
program page; each clinic's agent asks its clinic address about once an hour and takes only a NEWER version whose
SHA-256 matches, puts it in place and lets the Windows service restart it.
    python test_agent_update.py"""
import hashlib
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import agent_release  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


PROGRAM = b"MZ" + os.urandom(1_200_000)

print("--- 1. keeping an uploaded program")
rel_dir = os.path.join(tempfile.mkdtemp(), "agent_release")
for name, body, why in [("agent.json", PROGRAM, "named like"), ("ProfoundAgent-0.5.0.exe", b"MZ" + b"x" * 10, "isn't the program"),
                        ("ProfoundAgent-0.5.0.exe", b"PK" + os.urandom(1_200_000), "isn't the program")]:
    try:
        agent_release.save(rel_dir, name, io.BytesIO(body), "boss")
        check(f"refused: {why}", False)
    except ValueError as e:
        check(f"refused: {why}", why in str(e))
rel = agent_release.save(rel_dir, "ProfoundAgent-0.5.0.exe", io.BytesIO(PROGRAM), "boss@profound")
check("the program kept with its version (from the file name) and SHA-256",
      rel["version"] == "0.5.0" and rel["sha256"] == hashlib.sha256(PROGRAM).hexdigest()
      and agent_release.info(rel_dir)["uploaded_by"] == "boss@profound")
try:
    agent_release.save(rel_dir, "ProfoundAgent-0.4.9.exe", io.BytesIO(PROGRAM), "boss")
    check("an older version is refused (never a step back)", False)
except ValueError as e:
    check("an older version is refused (never a step back)", "isn't newer" in str(e))
check("versions compare as numbers (0.10.0 is newer than 0.9.9)",
      agent_release.version_tuple("0.10.0") > agent_release.version_tuple("0.9.9"))

print("--- 2. the agent updates itself")


class R:
    def __init__(self, code, body=None, raw=b""):
        self.status_code, self._b, self.raw = code, body, raw
        self.headers = {"content-type": "application/json"} if body is not None else {}

    def json(self):
        return self._b

    def iter_content(self, n):
        for i in range(0, len(self.raw), n):
            yield self.raw[i:i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Server:
    def __init__(self, info, body):
        self.info, self.body, self.files = info, body, 0

    def get(self, url, headers=None, timeout=None, stream=False, **kw):
        assert headers.get("X-Agent-Token") == "T"
        if url.endswith("/agent/update"):
            return R(200, self.info)
        if url.endswith("/agent/update/file"):
            self.files += 1
            return R(200, raw=self.body)
        return R(404, {})


CFG = dict(pa.DEFAULTS, server="https://srv.test", clinic="od1", agent_token="T", developer_key="D", customer_key="C",
           _path="t")


def installed_copy():
    d = tempfile.mkdtemp()
    exe = os.path.join(d, "ProfoundAgent.exe")
    open(exe, "wb").write(b"MZ old program")
    return d, exe


good = {"version": "9.0.0", "sha256": hashlib.sha256(PROGRAM).hexdigest(), "size": len(PROGRAM)}
d, exe = installed_copy()
ag = pa.Agent(dict(CFG), http=Server(good, PROGRAM))
check("a newer version: downloaded, checked and put in place", ag.update_once(exe=exe)
      and open(exe, "rb").read() == PROGRAM)
check("...the old program kept next to it (removed at the next start)",
      open(os.path.join(d, "ProfoundAgent.old.exe"), "rb").read() == b"MZ old program")

d, exe = installed_copy()
srv = Server(dict(good, version=pa.VERSION), PROGRAM)
check("the same version: nothing downloaded", not pa.Agent(dict(CFG), http=srv).update_once(exe=exe) and srv.files == 0)
srv = Server(dict(good, version="0.0.1"), PROGRAM)
check("an older version: nothing downloaded", not pa.Agent(dict(CFG), http=srv).update_once(exe=exe) and srv.files == 0)
srv = Server({}, PROGRAM)
check("nothing uploaded yet: nothing happens", not pa.Agent(dict(CFG), http=srv).update_once(exe=exe))

d, exe = installed_copy()
tampered = PROGRAM[:-1] + bytes([PROGRAM[-1] ^ 1])   # always another byte (PROGRAM is random: "!" could already be its last)
check("a download that doesn't match its SHA-256: NOT used, the program untouched",
      not pa.Agent(dict(CFG), http=Server(good, tampered)).update_once(exe=exe)
      and open(exe, "rb").read() == b"MZ old program" and not os.path.exists(os.path.join(d, "ProfoundAgent.new.exe")))
check("auto_update false in agent.json: never updates",
      not pa.Agent(dict(CFG, auto_update=False), http=Server(good, PROGRAM)).update_once(exe=exe))

print("--- 3. after an update the program ends with an error code, so the Windows service starts the new one")
ag = pa.Agent(dict(CFG), http=Server(good, PROGRAM))
ag.update_once = lambda: True
pa.UPDATE_FIRST_SECONDS = 0
ag.update_loop()
check("exit code 3 (not 0, which would leave the service stopped)", ag.exit_code == 3 and ag.stop.is_set())
import installer  # noqa: E402
check("...and the service restarts it on such an exit", 'onfailure action="restart"' in installer.SERVICE_XML)
check("only the installed copy updates itself (never a build run by hand)", not pa.Agent(dict(CFG)).installed())

print("--- 4. the server hands it out to the clinic's agent only")
os.environ["DATA_DIR"] = os.path.join(os.path.dirname(rel_dir), "od1")
check("the clinic's process finds the program next to the clinics' folders", agent_release.for_clinic() == rel_dir)
import webhook_server as ws  # noqa: E402
import config  # noqa: E402
config.AGENT_TOKEN = "T"
c = ws.app.test_client()
check("without the agent's token: refused", c.get("/agent/update").status_code == 401
      and c.get("/agent/update/file").status_code == 401)
r = c.get("/agent/update", headers={"X-Agent-Token": "T"})
check("with it: the version and SHA-256", r.get_json() == {k: rel[k] for k in ("version", "sha256", "size")})
r = c.get("/agent/update/file", headers={"X-Agent-Token": "T"})
check("...and the program itself", r.status_code == 200 and r.data == PROGRAM)

print(f"\n{'AGENT UPDATE TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
