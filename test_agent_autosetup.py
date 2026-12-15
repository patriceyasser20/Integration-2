"""The Profound Agent sets itself up at the clinic (Dec 15: "when the clinic installs the file, it starts working
automatically"): at its first start it makes its read-only database user with Open Dental's own database login, read
from Open Dental's settings file on that computer. Nobody types anything. A new install file from the dashboard
keeps that user. When Open Dental's login is kept scrambled, the agent still works (API Service only) and says so.
    python test_agent_autosetup.py"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


tmp = tempfile.mkdtemp()


def xml(name, body):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<ConnectionSettings><DatabaseConnection>' + body +
                "</DatabaseConnection></ConnectionSettings>")
    return path


print("--- 1. Open Dental's own database login, read from its settings file")
plain = xml("FreeDentalConfig.xml", "<ComputerName>localhost</ComputerName><Database>opendental</Database>"
                                    "<User>root</User><Password></Password><MySQLPassHash></MySQLPassHash>")
got = pa.open_dental_logins([plain])
check("the usual install: root with no password, on this computer",
      got == [{"host": "127.0.0.1", "name": "opendental", "user": "root", "password": ""}])
scrambled = xml("Scrambled.xml", "<ComputerName>localhost</ComputerName><Database>opendental</Database>"
                                 "<User>root</User><Password></Password><MySQLPassHash>x0Xx00==</MySQLPassHash>")
check("a password Open Dental keeps scrambled is NOT used (never decoded)", pa.open_dental_logins([scrambled]) == [])
web = xml("OpenDentalWebConfig.xml", "<ComputerName>SERVER1</ComputerName><Database>od_main</Database>"
                                     "<User>root</User><Password>s3cret</Password>")
check("the API Service's own settings: its server, database and plain password",
      pa.open_dental_logins([web]) == [{"host": "SERVER1", "name": "od_main", "user": "root", "password": "s3cret"}])
check("missing or broken files are skipped", pa.open_dental_logins([os.path.join(tmp, "none.xml"), scrambled, web])
      == [{"host": "SERVER1", "name": "od_main", "user": "root", "password": "s3cret"}])


class Cur:
    def __init__(self, log, has_db=True):
        self.log, self.has_db, self.rows = log, has_db, []

    def execute(self, sql, args=None):
        self.log.append((sql, args))
        self.rows = [("appointment",)] if sql.startswith("SHOW TABLES") and self.has_db else []

    def fetchall(self):
        return self.rows


class Con:
    def __init__(self, log, has_db=True):
        self.c = Cur(log, has_db)

    def cursor(self):
        return self.c

    def close(self):
        pass


print("--- 2. the first start: the read-only user is made by itself")
folder = tempfile.mkdtemp()
path = os.path.join(folder, "agent.json")
file_from_dashboard = {"server": "https://srv.test", "clinic": "od1", "agent_token": "T", "developer_key": "D",
                       "customer_key": "C", "database": {"host": "127.0.0.1", "port": 3306, "name": "opendental",
                                                         "user": "", "password": ""}}
json.dump(file_from_dashboard, open(path, "w"))
cfg = pa.load_config(path)
sql, used = [], []
res = pa.auto_setup_database(cfg, logins=pa.open_dental_logins([plain]),
                             connect_for=lambda login: used.append(login) or (lambda: Con(sql)))
check("made with Open Dental's own login (root, no password)", res == "made" and used[0]["user"] == "root")
check("...a user that can ONLY read (SELECT), never write",
      any("GRANT SELECT ON `opendental`.*" in q for q, _ in sql) and not any("GRANT ALL" in q or "INSERT" in q
                                                                          for q, _ in sql))
saved = json.load(open(path))["database"]
check("...saved in agent.json (its random password too)", saved["user"] == "profound_ro" and len(saved["password"]) > 20)
check("...and kept apart, for when agent.json is replaced",
      json.load(open(os.path.join(folder, "agent_database.json")))["user"] == "profound_ro")
check("...used at once by this run", cfg["database"]["user"] == "profound_ro")
check("Open Dental's administrator login is saved nowhere",
      "root" not in open(path).read() and "root" not in open(os.path.join(folder, "agent_database.json")).read())

print("--- 3. later starts and a new install file")
sql.clear()
check("next start: already set, nothing made again", pa.auto_setup_database(pa.load_config(path), logins=[]) == "ready"
      and not sql)
json.dump(file_from_dashboard, open(path, "w"))          # a new install file from the dashboard (no database user)
cfg = pa.load_config(path)
check("a new install file keeps the user made before (no new step)", cfg["database"]["user"] == "profound_ro"
      and pa.auto_setup_database(cfg, logins=[]) == "ready")

print("--- 4. when it can't: the agent still works, and says so")
folder2 = tempfile.mkdtemp()
path2 = os.path.join(folder2, "agent.json")
json.dump(file_from_dashboard, open(path2, "w"))
cfg = pa.load_config(path2)
check("no readable login (scrambled): 'needs a hand', reads stay on the API Service",
      pa.auto_setup_database(cfg, logins=pa.open_dental_logins([scrambled])) == "needs a hand"
      and not cfg["database"]["user"])
bad = []


def refuse(login):
    def c():
        raise RuntimeError("Access denied for user 'root'")
    return c


check("a login the database refuses: the next one is tried",
      pa.auto_setup_database(cfg, logins=[{"host": "127.0.0.1", "name": "opendental", "user": "root", "password": "x"},
                                          {"host": "127.0.0.1", "name": "opendental", "user": "root", "password": ""}],
                             connect_for=lambda login: refuse(login) if login["password"] else (lambda: Con(bad)))
      == "made")
folder3 = tempfile.mkdtemp()
path3 = os.path.join(folder3, "agent.json")
json.dump(file_from_dashboard, open(path3, "w"))
check("a database without Open Dental's tables: not made there",
      pa.auto_setup_database(pa.load_config(path3), logins=pa.open_dental_logins([plain]),
                             connect_for=lambda login: (lambda: Con([], has_db=False))) == "needs a hand")

import io, logging  # noqa: E401,E402
buf = io.StringIO()
h = logging.StreamHandler(buf)
pa.log.addHandler(h)
pa.auto_setup_database(pa.load_config(path3), logins=[], warn=False)
pa.log.removeHandler(h)
check("warn=False (the installer): no technical line", "couldn't be made" not in buf.getvalue())

print(f"\n{'AGENT AUTO-SETUP TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
