"""Trusted owner setup. Runs on the server only, never over the web.

    python -m balding.manage create-owner --email you@example.com --username owner
    python -m balding.manage promote-owner --username existing_user
    python -m balding.manage backup [--dest backups]
    python -m balding.manage import-prices EURUSD eurusd_m5.csv [more.csv|histdata.zip ...] [--tz 2]   (real candles you exported; tz = file's UTC offset)
    python -m balding.manage restore backups/balding-backup-....tar.gz --yes   (stop the app first)

The password is typed at a hidden prompt (or BALDING_OWNER_PASSWORD for automated setups).
"""
import argparse
import getpass
import os
import sys

from werkzeug.security import generate_password_hash

from datetime import datetime, timezone
from pathlib import Path

from . import backup as backup_mod
from .app import create_app
from .auth import new_ref_code
from .models import SiteSetting, User, db


def main(argv=None):
    p = argparse.ArgumentParser(prog="balding.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-owner")
    c.add_argument("--email", required=True)
    c.add_argument("--username", required=True)
    pr = sub.add_parser("promote-owner")
    pr.add_argument("--username", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--dest", default=os.environ.get("BALDING_BACKUP_DIR", "backups"))
    r = sub.add_parser("restore")
    r.add_argument("archive")
    r.add_argument("--yes", action="store_true")
    ip = sub.add_parser("import-prices")
    ip.add_argument("market")
    ip.add_argument("file", nargs="+", help=".csv files or HistData .zip downloads (merged into existing prices)")
    ip.add_argument("--tz", type=float, default=None, help="hours the file's times are ahead of UTC (MT5 server time is often 2 or 3); default: HistData -5, others 0")
    a = p.parse_args(argv)
    data = Path(os.environ.get("BALDING_DATA", Path(__file__).resolve().parent.parent / "data"))
    if a.cmd == "restore":
        if not a.yes:
            sys.exit("Stop the app, then run again with --yes. The current data folder is moved aside, not deleted.")
        aside = backup_mod.restore(Path(a.archive), data)
        print(f"Restored into {data}. Previous data kept at {aside}.")
        return
    if a.cmd == "import-prices":
        from . import marketdata, pipeline
        m = a.market.upper()
        if m not in pipeline.MARKET_NAMES:
            sys.exit(f"Unknown market {m}. Use one of: {', '.join(pipeline.MARKET_NAMES)}")
        try:
            out = marketdata.import_prices(data / "prices", m, [(f, Path(f).read_bytes()) for f in a.file], a.tz)
        except UnicodeDecodeError:
            sys.exit("Not imported: the file is not text. Export as CSV.")
        except ValueError as e:
            sys.exit(f"Not imported: {e}")
        print(f"Imported {out['candles']} {out['timeframe']} candles for {m}, {out['from']} to {out['to']} (UTC).")
        return
    app = create_app(data)
    if a.cmd == "backup":
        out = backup_mod.backup(data, Path(a.dest))
        with app.app_context():
            row = db.session.get(SiteSetting, "backup_last") or SiteSetting(key="backup_last")
            row.value = datetime.now(timezone.utc).isoformat()
            db.session.add(row)
            db.session.commit()
        print(f"Backup written: {out} (private: contains customer screenshots and records).")
        return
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
