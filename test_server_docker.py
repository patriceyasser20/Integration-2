"""The server's Docker image (Dockerfile + .dockerignore): checks of the files, no Docker needed.

The image runs exactly what Render runs: the deploy/ folder made by prepare_deploy.py, started with
python webhook_server.py. Render itself is NOT changed: it keeps its Python runtime and never reads this Dockerfile.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def read(name):
    path = os.path.join(HERE, name)
    return open(path, encoding="utf-8").read() if os.path.isfile(path) else ""


df = read("Dockerfile")
ignore = [l.strip() for l in read(".dockerignore").splitlines() if l.strip() and not l.strip().startswith("#")]
lines = [l.strip() for l in df.splitlines() if l.strip() and not l.strip().startswith("#")]


def sent_to_docker(path):
    """True if Docker would send this file to the build (the .dockerignore rules, last match wins; ** = any folders)."""
    keep = True
    for rule in ignore:
        neg = rule.startswith("!")
        pat = rule[1:] if neg else rule
        pat = pat.rstrip("/")
        parts = path.split("/")
        rx = re.escape(pat).replace(r"\*\*/", "(?:.*/)?").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        hit = any(re.fullmatch(rx, "/".join(parts[:i])) for i in range(1, len(parts) + 1))
        if hit:
            keep = neg
    return keep


print("--- the image")
check("there is a Dockerfile for the server", bool(df))
tests_from = re.search(r"^FROM (\S+)", read("Dockerfile.tests"), re.M)
check("same Python as Render and the tests image (python:3.12.7-slim)",
      re.search(r"^FROM python:3\.12\.7-slim\b", df, re.M) is not None
      and tests_from is not None and tests_from.group(1) == "python:3.12.7-slim")
check("installs the server's own requirements (deploy/requirements.txt)", "COPY deploy/requirements.txt" in df
      and "pip install --no-cache-dir -r" in df)
copies = [l for l in lines if l.startswith("COPY")]
check("copies only the deploy/ folder (never config.py, saved data or secret files from the project folder)",
      copies and all(re.match(r"COPY (--chown=\S+ )?deploy/", l) for l in copies))
check("runs as Render's own user (uid 1000, gid 1000, named render), not root: Render's Python runtime runs as "
      "render (id: uid=1000(render) gid=1000(render)), so the files on the disk stay render's and switching back "
      "to Python 3 still works",
      re.search(r"^USER 1000:1000\s*$", df, re.M) is not None
      and "groupadd --gid 1000 render" in df and "useradd --uid 1000 --gid 1000" in df and " render" in df)
check("... and /data (the default when DATA_DIR isn't set) belongs to that user", "chown 1000:1000 /data" in df)
check("... and so does the program folder, like on Render (render owns ~/project/src/deploy): a file written next to "
      "the program still works", "COPY --chown=1000:1000 deploy/ /app/" in df)
check("no ARG lines: Render hands every environment variable (keys too) to the build, only a declared ARG would use it",
      re.search(r"^ARG\b", df, re.M) is None)
check("saved files go to /data (a volume), like Render's disk", "DATA_DIR=/data" in df and "VOLUME" in df and "/data" in df)
check("listens on PORT (10000, like Render)", "PORT=10000" in df and "EXPOSE 10000" in df)
check("Docker can see if it is healthy (/health)", "HEALTHCHECK" in df and "/health" in df)
check("starts the same way as on Render: python webhook_server.py", 'CMD ["python", "webhook_server.py"]' in df)
check("no secrets written into the image", not re.search(r"(?i)^(ENV|ARG)\b.*(TOKEN|PASSWORD|SECRET|_KEY|DATABASE_URL)", df, re.M))

print("--- what Docker is allowed to read from your folder")
check(".dockerignore starts by leaving everything out (Render copies the Secret Files into the build folder: they stay out)",
      bool(ignore) and ignore[0] == "*")
for f in ["clinic_mississauga.json", "some_secret_file", "vault.key", ".env"]:
    check("a Secret File copied by Render stays out: " + f, not sent_to_docker(f))
for f in ["deploy/webhook_server.py", "deploy/requirements.txt", "deploy/dashboard/app.py", "requirements.txt"]:
    check("sent: " + f, sent_to_docker(f))
for f in ["config.py", "local_data/x.json", "problems.json", "import_done.json", "contact_map.json", "apt_map.json",
          ".env", "ghl_auth.json", "clinic_mississauga.json", "deploy/clinic_demo.json", "deploy/apt_map.json",
          "deploy/.env", "deploy/__pycache__/x.pyc", "deploy/clinic_data/demo/state.json", ".git/config",
          ".github/workflows/x.yml", ".mcp.json"]:
    check("kept out: " + f, not sent_to_docker(f))

print("--- Render is not changed")
check("no Dockerfile inside deploy/ (Render's folder): Render keeps its Python runtime",
      not os.path.exists(os.path.join(HERE, "deploy", "Dockerfile")))
check("prepare_deploy.py does not copy the Dockerfile into deploy/", "Dockerfile" not in read("prepare_deploy.py"))

print("--- the helper")
for name in ["docker-server.cmd", "docker-server.sh"]:
    s = read(name)
    check(name + " builds the image from the project folder", "docker build" in s and "-t profound-connector" in s)
    check(name + " only tries it with no clinics (never starts real clinics next to Render)",
          "CLINICS=" in s and "--env-file" not in s and "/etc/secrets" not in s and "127.0.0.1:10000:10000" in s)

print()
print("all passed" if not failed else f"{failed} FAILED")
raise SystemExit(1 if failed else 0)
