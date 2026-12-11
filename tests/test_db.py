import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402


def lead(email, **kw):
    return {"firstName": "A", "email": email, "companyDomain": kw.pop("domain", ""), "n": kw.pop("n", 1), **kw}


def email_key(r):
    return r["email"].lower() if r.get("email") else None


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.store = db.Store(os.path.join(self.dir, "leads.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_roundtrip_keeps_types_unicode_and_column_order(self):
        row = {"z": 1, "a": "é☃", "m": "", "companySize": 12, "x": "12"}
        self.store.add([row])
        got = self.store.last()
        self.assertEqual(got, [row])
        self.assertEqual(list(got[0]), ["z", "a", "m", "companySize", "x"])
        self.assertIsInstance(got[0]["companySize"], int)
        self.assertIsInstance(got[0]["x"], str)

    def test_add_with_dedupe_skips_existing_and_in_batch_duplicates(self):
        self.store.add([lead("a@x.com")])
        n = self.store.add([lead("A@x.com"), lead("b@x.com"), lead("b@x.com"), lead("")], email_key)
        self.assertEqual(n, 2)            # b@x.com once + the empty-email row (key None is never a duplicate)
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.add([lead(""), lead("")], email_key), 2)

    def test_add_without_keyfn_keeps_everything(self):
        self.assertEqual(self.store.add([lead("a@x.com"), lead("a@x.com")]), 2)

    def test_remove_duplicates_keeps_first(self):
        self.store.add([lead("a@x.com", n=1), lead("b@x.com"), lead("a@x.com", n=2)])
        self.assertEqual(self.store.remove_duplicates(email_key), 1)
        self.assertEqual([r["n"] for r in self.store.last() if r["email"] == "a@x.com"], [1])

    def test_page_search_and_order(self):
        self.store.add([lead("r%d@x.com" % i, n=i, city="Paris" if i % 2 else "Rome") for i in range(10)])
        total, off, rows = self.store.page("", 4, 0)
        self.assertEqual((total, off, [r["n"] for r in rows]), (10, 0, [9, 8, 7, 6]))   # newest first
        total, off, rows = self.store.page("PARIS", 100, 0)
        self.assertEqual(total, 5)
        self.assertEqual(self.store.page("", 4, 9)[1], 8)          # offset snaps to a page boundary
        self.assertEqual(self.store.page("nothing-matches", 4, 0)[0:2], (0, 0))

    def test_helper_sets_and_columns(self):
        self.store.add([lead(" Mix@Case.com ", domain="Ex.COM"), {"other": 1}])
        self.assertEqual(self.store.emails(), {"mix@case.com"})
        self.assertEqual(self.store.domains(), {"ex.com"})
        self.assertEqual(self.store.columns(), ["firstName", "email", "companyDomain", "n", "other"])

    def test_clear_and_kv(self):
        self.store.add([lead("a@x.com")])
        self.store.put("config", {"cap": 5})
        self.store.clear()
        self.assertEqual((self.store.count(), self.store.columns()), (0, []))
        self.assertEqual(self.store.get("config"), {"cap": 5})
        self.assertEqual(self.store.get("missing", "dflt"), "dflt")

    def test_data_survives_reopen(self):
        self.store.add([lead("a@x.com")])
        self.store.put("state", {"runs": 1})
        self.store.close()
        again = db.Store(os.path.join(self.dir, "leads.db"))
        self.assertEqual(again.count(), 1)
        self.assertEqual(again.get("state"), {"runs": 1})
        again.close()


class MigrationTests(unittest.TestCase):
    def test_legacy_json_is_imported_losslessly_once(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [{"email": "a@x.com", "companySize": 5, "t": "é"}, {"email": "", "x": None}, {"email": "b@x.com"}]
            with open(os.path.join(d, "leads.json"), "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False)
            with open(os.path.join(d, "config.json"), "w") as f:
                json.dump({"cap": 9}, f)
            s = db.Store(os.path.join(d, "leads.db"))
            self.assertEqual(db.migrate_legacy_json(s, d, log=lambda m: None), 3)
            self.assertEqual([r for _, r in s.iter_rows()], rows)
            self.assertEqual(s.get("config"), {"cap": 9})
            self.assertEqual(db.migrate_legacy_json(s, d, log=lambda m: None), 0)   # never imports twice
            s.clear()                                                                # ...and never resurrects cleared rows
            self.assertEqual(db.migrate_legacy_json(s, d, log=lambda m: None), 0)
            self.assertEqual(s.count(), 0)
            self.assertTrue(os.path.exists(os.path.join(d, "leads.json")))           # original left untouched
            s.close()

    def test_fresh_install_without_json_is_fine(self):
        with tempfile.TemporaryDirectory() as d:
            s = db.Store(os.path.join(d, "leads.db"))
            self.assertEqual(db.migrate_legacy_json(s, d, log=lambda m: None), 0)
            self.assertEqual(s.count(), 0)
            s.close()

    def test_bad_leads_file_is_refused_not_half_imported(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "leads.json"), "w") as f:
                f.write('{"not": "a list"}')
            s = db.Store(os.path.join(d, "leads.db"))
            with self.assertRaises(ValueError):
                db.migrate_legacy_json(s, d, log=lambda m: None)
            self.assertEqual(s.count(), 0)
            s.close()


if __name__ == "__main__":
    unittest.main()
