"""Convert an old data/*.json install to SQLite and prove nothing was lost.

    python migrate_json_to_sqlite.py                 # uses ./data
    python migrate_json_to_sqlite.py --data-dir D    # another folder
    python migrate_json_to_sqlite.py --verify-only   # just compare, change nothing

You normally do NOT need this: server.py performs the same import automatically on first start.
The JSON files are never modified or deleted. Exit code 0 = every lead and setting matched.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db  # noqa: E402


def verify(store, data_dir):
    problems = 0
    path = os.path.join(data_dir, "leads.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            src = json.load(f)
        got = [r for _, r in store.iter_rows()]
        print("leads.json: %d rows | database: %d rows" % (len(src), len(got)))
        if len(src) != len(got):
            problems += 1
            print("  MISMATCH in row count")
        bad = 0
        for i, (a, b) in enumerate(zip(src, got)):
            # == compares values and types (1 != "1"); the list() compare checks column order too
            if a != b or list(a) != list(b) or any(type(a[k]) is not type(b[k]) for k in a):
                bad += 1
                if bad <= 3:
                    print("  row %d differs" % i)
        if bad:
            problems += 1
            print("  %d rows differ" % bad)
        else:
            print("  every row identical (values, types, column order, row order)")
    for fname, name in db.LEGACY_KV.items():
        p = os.path.join(data_dir, fname)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                src = json.load(f)
            same = store.get(name) == src
            print("%-18s %s" % (fname, "identical" if same else "DIFFERENT (settings changed since import?)"))
            if not same:
                problems += 1
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    ap.add_argument("--db", default=None, help="database file (default: <data-dir>/leads.db)")
    ap.add_argument("--verify-only", action="store_true")
    a = ap.parse_args()
    path = a.db or os.path.join(a.data_dir, "leads.db")
    store = db.Store(path)
    if not a.verify_only:
        n = db.migrate_legacy_json(store, a.data_dir)
        print("Imported %d leads -> %s" % (n, path) if n else "Nothing to import (database already has leads or no leads.json)")
    sys.exit(1 if verify(store, a.data_dir) else 0)


if __name__ == "__main__":
    main()
