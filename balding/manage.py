"""Trusted owner setup. Runs on the server only, never over the web.

    python -m balding.manage create-owner --email you@example.com --username owner
    python -m balding.manage promote-owner --username existing_user

The password is typed at a hidden prompt (or BALDING_OWNER_PASSWORD for automated setups).
"""
import argparse
import getpass
import os
import sys

from werkzeug.security import generate_password_hash

from .app import create_app
from .auth import new_ref_code
from .models import User, db


def main(argv=None):
    p = argparse.ArgumentParser(prog="balding.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-owner")
    c.add_argument("--email", required=True)
    c.add_argument("--username", required=True)
    pr = sub.add_parser("promote-owner")
    pr.add_argument("--username", required=True)
    a = p.parse_args(argv)
    app = create_app()
    with app.app_context():
        if a.cmd == "create-owner":
            pw = os.environ.get("BALDING_OWNER_PASSWORD") or getpass.getpass("Owner password (min 10 chars): ")
            if len(pw) < 10:
                sys.exit("Password too short.")
            if User.query.filter((User.email == a.email.lower()) | (User.username == a.username)).first():
                sys.exit("That email or username exists. Use promote-owner instead.")
            db.session.add(User(email=a.email.lower(), username=a.username, password_hash=generate_password_hash(pw),
                                is_owner=True, ref_code=new_ref_code()))
        else:
            u = User.query.filter_by(username=a.username).first() or sys.exit("No such user.")
            u.is_owner = True
            u.session_version += 1
        db.session.commit()
        print("Owner ready.")


if __name__ == "__main__":
    main()
