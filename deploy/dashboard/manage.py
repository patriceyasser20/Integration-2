"""Dashboard accounts, from the Render Shell (cd ~/project/src/deploy first).

    python -m dashboard.manage add EMAIL ROLE        make an account; prints its FIRST password once
    python -m dashboard.manage reset EMAIL           new first password (printed once)
    python -m dashboard.manage disable EMAIL         / enable EMAIL
    python -m dashboard.manage list                  accounts (no passwords)

ROLE (phase 1): profound_admin | profound_staff
Give the first password to the person in person or by phone, never by email or chat. They must change it at first
sign-in.
"""
import sys

from . import store


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 1
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "add" and len(rest) >= 2:
            if rest[1] not in store.PROFOUND:
                raise ValueError("phase 1 has Profound accounts only: profound_admin or profound_staff")
            pw = store.add_user(rest[0], rest[1])
            store.audit("render-shell", "added account", f"{store.norm_email(rest[0])} ({rest[1]})")
            print(f"Account made: {store.norm_email(rest[0])} ({store.ROLES[rest[1]]})")
            print(f"First password (shown only now): {pw}")
        elif cmd == "reset" and rest:
            pw = store.reset_password(rest[0])
            store.audit("render-shell", "reset password", store.norm_email(rest[0]))
            print(f"New first password for {store.norm_email(rest[0])} (shown only now): {pw}")
        elif cmd in ("disable", "enable") and rest:
            store.set_disabled(rest[0], cmd == "disable")
            store.audit("render-shell", f"{cmd}d account", store.norm_email(rest[0]))
            print(f"{store.norm_email(rest[0])}: {cmd}d")
        elif cmd == "list":
            for email, u in store.list_users():
                state = "disabled" if u.get("disabled") else ("must change password" if u.get("must_change") else "ok")
                print(f"  {email:<40} {store.ROLES.get(u['role'], u['role']):<16} {state:<22} "
                      f"last sign-in {u.get('last_login') or '-'}")
        else:
            print(__doc__); return 1
    except ValueError as e:
        print(f"Not done: {e}."); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
