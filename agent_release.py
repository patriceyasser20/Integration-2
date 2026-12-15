"""The newest Profound Agent program, for clinic computers to update themselves (Dec 15).

Profound uploads ProfoundAgent-<version>.exe (made by agent\\build.cmd) on the dashboard; it's kept on the server's
disk, next to the clinics' folders, with its SHA-256. Each clinic's agent asks its own clinic address (with its token)
about once an hour: GET /agent/update says the version and the SHA-256, GET /agent/update/file sends the program. The
agent takes only a NEWER version whose SHA-256 matches, and Windows doesn't warn about it (it isn't a browser
download), so no code-signing certificate is needed for updates.
"""
import hashlib
import json
import os
import re
import time

FOLDER = "agent_release"
NAME_RE = re.compile(r"^ProfoundAgent-(\d+)\.(\d+)\.(\d+)\.exe$", re.I)
MAX_BYTES = 80 * 2**20


def folder(data_root):
    return os.path.join(data_root, FOLDER)


def for_clinic():
    """The release folder seen from a clinic's own process (its DATA_DIR is <data root>/<clinic id>)."""
    data_dir = os.environ.get("DATA_DIR") or os.getcwd()
    return folder(os.path.dirname(os.path.abspath(data_dir)))


def version_tuple(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return ()


def info(path):
    """{"version", "sha256", "size", "uploaded_at", "uploaded_by"} of the program kept, or None."""
    try:
        with open(os.path.join(path, "release.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not os.path.exists(os.path.join(path, "ProfoundAgent.exe")):
        return None
    return data if isinstance(data, dict) and data.get("version") and data.get("sha256") else None


def save(path, filename, stream, who):
    """Keeps an uploaded program. ValueError (plain words) when it isn't one."""
    m = NAME_RE.match(os.path.basename(str(filename or "")))
    if not m:
        raise ValueError("pick the file named like ProfoundAgent-0.3.1.exe (the build makes it, in agent\\dist)")
    version = ".".join(m.groups())
    old = info(path)
    if old and version_tuple(version) <= version_tuple(old["version"]):
        raise ValueError(f"version {version} isn't newer than the one clinics already have ({old['version']})")
    os.makedirs(path, exist_ok=True)
    tmp = os.path.join(path, "upload.tmp")
    digest, size, head = hashlib.sha256(), 0, b""
    with open(tmp, "wb") as f:
        while True:
            chunk = stream.read(1 << 20)
            if not chunk:
                break
            if not head:
                head = chunk[:2]
            size += len(chunk)
            if size > MAX_BYTES:
                f.close()
                os.remove(tmp)
                raise ValueError("that file is far too big to be the program")
            digest.update(chunk)
            f.write(chunk)
    if head != b"MZ" or size < 1_000_000:
        os.remove(tmp)
        raise ValueError("that file isn't the program (a Windows program file was expected)")
    os.replace(tmp, os.path.join(path, "ProfoundAgent.exe"))
    data = {"version": version, "sha256": digest.hexdigest(), "size": size,
            "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"), "uploaded_ts": time.time(), "uploaded_by": who}
    with open(os.path.join(path, "release.json.tmp"), "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(os.path.join(path, "release.json.tmp"), os.path.join(path, "release.json"))
    return data
