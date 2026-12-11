"""SQLite storage for Leads Harvester. Python 3.9+, standard library only.

Everything the app used to keep in data/*.json now lives in ONE file: data/leads.db

  leads   one row per lead. The complete lead is stored as JSON in `data`, so no column and
          no value (including int/str types and column order) is ever lost or reshaped.
          `email_lc`, `domain_lc` and `search` are helper columns used for fast look-ups.
  kv      small named JSON documents: config, state, find, find_seen, find_used, used_combos.

Old installs are converted automatically on first start (see migrate_legacy_json). The old
JSON files are never modified or deleted.
"""
import json
import os
import sqlite3
import threading

SCHEMA_VERSION = 1

# legacy file name -> kv name
LEGACY_KV = {
    "config.json": "config",
    "state.json": "state",
    "find.json": "find",
    "find_seen.json": "find_seen",
    "find_used.json": "find_used",
    "used_combos.json": "used_combos",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    email_lc  TEXT NOT NULL DEFAULT '',
    domain_lc TEXT NOT NULL DEFAULT '',
    search    TEXT NOT NULL DEFAULT '',
    data      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_email  ON leads(email_lc);
CREATE INDEX IF NOT EXISTS idx_leads_domain ON leads(domain_lc);
CREATE TABLE IF NOT EXISTS kv (
    name  TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _norm(v):
    return str(v).strip().lower()


def _dumps(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def _helpers(row):
    """(email_lc, domain_lc, search_text) for one lead dict."""
    email = _norm(row["email"]) if row.get("email") else ""
    domain = _norm(row["companyDomain"]) if row.get("companyDomain") else ""
    search = "\n".join(str(v).lower() for v in row.values())
    return email, domain, search


class Store:
    """Thread-safe wrapper around one SQLite file (one connection per thread, WAL mode)."""

    def __init__(self, path):
        self.path = path
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        self._local = threading.local()
        self._write = threading.RLock()
        with self._conn() as c:
            c.executescript(_SCHEMA)
            c.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)

    # ---- connection ----
    def _conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.c = c
        return c

    def close(self):
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    # ---- kv documents ----
    def get(self, name, default=None):
        row = self._conn().execute("SELECT value FROM kv WHERE name=?", (name,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except ValueError:
            return default

    def put(self, name, value):
        with self._write, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO kv(name, value) VALUES (?, ?)", (name, _dumps(value)))

    # ---- leads: reading ----
    def count(self):
        return self._conn().execute("SELECT COUNT(*) FROM leads").fetchone()[0]

    def columns(self):
        """Every column name that appears in any lead, in order of first appearance."""
        cols = self.get("_columns")
        if cols is None:
            cols = self._rebuild_columns()
        return cols

    def _rebuild_columns(self):
        seen = {}
        for _id, row in self.iter_rows():
            for k in row:
                seen[k] = 1
        cols = list(seen)
        self.put("_columns", cols)
        return cols

    def iter_rows(self, newest_first=False):
        """Yield (id, lead_dict)."""
        order = "DESC" if newest_first else "ASC"
        cur = self._conn().execute("SELECT id, data FROM leads ORDER BY id %s" % order)
        for rid, data in cur:
            yield rid, json.loads(data)

    def page(self, q, limit, offset):
        """Newest first. Returns (filtered_total, offset_used, rows). Same paging rules as before."""
        c = self._conn()
        q = (q or "").lower()
        if q:
            where, args = "WHERE instr(search, ?) > 0", (q,)
        else:
            where, args = "", ()
        filtered = c.execute("SELECT COUNT(*) FROM leads " + where, args).fetchone()[0]
        offset = max(0, min(int(offset), max(0, filtered - 1)))
        offset = offset // limit * limit
        cur = c.execute("SELECT data FROM leads %s ORDER BY id DESC LIMIT ? OFFSET ?" % where,
                        args + (int(limit), offset))
        return filtered, offset, [json.loads(r[0]) for r in cur]

    def last(self, n=None):
        """The newest n leads (all if n is None), returned oldest first."""
        if n is None:
            return [r for _, r in self.iter_rows()]
        cur = self._conn().execute("SELECT data FROM leads ORDER BY id DESC LIMIT ?", (int(n),))
        return [json.loads(r[0]) for r in cur][::-1]

    def emails(self):
        cur = self._conn().execute("SELECT DISTINCT email_lc FROM leads WHERE email_lc != ''")
        return {r[0] for r in cur}

    def domains(self):
        cur = self._conn().execute("SELECT DISTINCT domain_lc FROM leads WHERE domain_lc != ''")
        return {r[0] for r in cur}

    # ---- leads: writing ----
    def add(self, rows, keyfn=None):
        """Append leads. With keyfn, rows whose key already exists (or repeats inside `rows`) are skipped;
        a key of None never counts as a duplicate. Returns how many rows were inserted."""
        rows = list(rows)
        if not rows:
            return 0
        with self._write:
            seen = None
            if keyfn is not None:
                seen = {keyfn(r) for _, r in self.iter_rows()}
                seen.discard(None)
            fresh = []
            for r in rows:
                if keyfn is not None:
                    k = keyfn(r)
                    if k is not None:
                        if k in seen:
                            continue
                        seen.add(k)
                fresh.append(r)
            self._insert(fresh)
            return len(fresh)

    def _insert(self, rows):
        if not rows:
            return
        known = self.get("_columns")
        c = self._conn()
        with c:
            for r in rows:
                email, domain, search = _helpers(r)
                c.execute("INSERT INTO leads(email_lc, domain_lc, search, data) VALUES (?,?,?,?)",
                          (email, domain, search, _dumps(r)))
        if known is not None:
            have = set(known)
            extra = [k for r in rows for k in r if k not in have and not have.add(k)]
            if extra:
                self.put("_columns", known + extra)
        else:
            self._rebuild_columns()

    def remove_duplicates(self, keyfn):
        """Keep the first lead of every key, delete later ones. Returns how many were removed."""
        with self._write:
            seen, drop = set(), []
            for rid, r in self.iter_rows():
                k = keyfn(r)
                if k is None or k not in seen:
                    seen.add(k)
                else:
                    drop.append(rid)
            c = self._conn()
            with c:
                for i in range(0, len(drop), 500):
                    part = drop[i:i + 500]
                    c.execute("DELETE FROM leads WHERE id IN (%s)" % ",".join("?" * len(part)), part)
            if drop:
                self._rebuild_columns()
            return len(drop)

    def clear(self):
        with self._write:
            c = self._conn()
            with c:
                c.execute("DELETE FROM leads")
            self.put("_columns", [])


# ----------------------------------------------------------------------------
# one-time import of the old data/*.json files
# ----------------------------------------------------------------------------
def migrate_legacy_json(store, data_dir, log=print):
    """Import data/leads.json and the small settings files into SQLite.

    Runs only while the database has no leads and the import has not run before, so it can
    never create duplicates. The JSON files are left exactly as they are.
    Returns the number of leads imported (0 if nothing was done).
    """
    if store.get("_migrated_from_json"):
        return 0
    leads_file = os.path.join(data_dir, "leads.json")
    imported = 0
    if os.path.exists(leads_file) and store.count() == 0:
        with open(leads_file, encoding="utf-8") as f:
            rows = json.load(f)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("%s is not a list of lead objects; not importing" % leads_file)
        with store._write:
            c = store._conn()
            with c:   # one transaction: either every lead is imported or none
                for r in rows:
                    email, domain, search = _helpers(r)
                    c.execute("INSERT INTO leads(email_lc, domain_lc, search, data) VALUES (?,?,?,?)",
                              (email, domain, search, _dumps(r)))
            store._rebuild_columns()
        imported = store.count()
        if imported != len(rows):
            raise RuntimeError("Import check failed: %d leads in file, %d in database" % (len(rows), imported))
        log("Imported %d leads from leads.json into SQLite" % imported)
    for fname, name in LEGACY_KV.items():
        p = os.path.join(data_dir, fname)
        if os.path.exists(p) and store.get(name) is None:
            try:
                with open(p, encoding="utf-8") as f:
                    store.put(name, json.load(f))
            except ValueError:
                log("Skipped unreadable %s" % fname)
    if imported:   # remember it, so clearing all leads later never brings the old file's rows back
        store.put("_migrated_from_json", {"leads": imported})
    return imported
