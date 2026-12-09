"""
Backup tool for the Owner or support (Phase 10, Dec 2026). Run from the
SmartGrocer folder, with SmartGrocer CLOSED on every till:

    python -m smartgrocer.backup_tool check  <backup.db>
    python -m smartgrocer.backup_tool decrypt <backup.sgbak> <out.db>
    python -m smartgrocer.backup_tool restore <backup.db or .sgbak>
    python -m smartgrocer.backup_tool encrypt <folder>      (encrypted copy of the live database)

`restore` first saves the current database in data/pre_restore/, so a
restore can itself be undone.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import tempfile
from pathlib import Path

from . import db, reports


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m smartgrocer.backup_tool")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("file")
    d = sub.add_parser("decrypt"); d.add_argument("file"); d.add_argument("out")
    r = sub.add_parser("restore"); r.add_argument("file")
    e = sub.add_parser("encrypt"); e.add_argument("folder")
    p.add_argument("--db", default=str(db.DEFAULT_DB_PATH))
    a = p.parse_args(argv)
    try:
        if a.cmd == "check":
            reports._verify_sqlite_file(a.file)
            print("OK - the backup is readable and passes the integrity check.")
        elif a.cmd == "decrypt":
            reports.decrypt_backup(a.file, getpass.getpass("Passphrase: "), a.out)
            print("Decrypted and checked:", a.out)
        elif a.cmd == "encrypt":
            pw = getpass.getpass("New passphrase (8+ characters): ")
            if pw != getpass.getpass("Repeat it: "):
                print("The two passphrases don't match.")
                return 1
            print("Saved:", reports.encrypted_backup(a.db, a.folder, pw))
        elif a.cmd == "restore":
            src = Path(a.file)
            if src.suffix == ".sgbak":
                tmp = Path(tempfile.mkdtemp()) / "restore.db"
                src = Path(reports.decrypt_backup(src, getpass.getpass("Passphrase: "), tmp))
            answer = input(f"Replace the database {a.db} with {a.file}? Every till must be closed. Type YES: ")
            if answer != "YES":
                print("Cancelled.")
                return 1
            safety = reports.restore_database(src, a.db)
            print("Restored. The replaced database was saved as:", safety or "(there was none)")
    except (ValueError, OSError) as err:
        print("Error:", err)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
