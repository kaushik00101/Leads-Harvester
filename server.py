"""Leads Harvester backend - Python 3.9+, standard library only.

Run:  python server.py     then open http://localhost:3000
The Apify token, actor ID and actor input JSON live in api.py.
"""
import json
import os
import random
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import api
import discover

PORT = int(os.environ.get("PORT", 3000))
HOST = os.environ.get("HOST", "127.0.0.1")
KEY = os.environ.get("ACCESS_KEY", "")
BASE = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(BASE, "data")
os.makedirs(D, exist_ok=True)

lock = threading.RLock()


# ---------- persistence ----------
def rd(name, default):
    try:
        with open(os.path.join(D, name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def wr(name, value):
    p = os.path.join(D, name)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(p + ".tmp", p)


# ---------- state ----------
cfg = {"cap": 500, "autoDedupe": True, "dedupeKey": "__auto"}
_saved = rd("config.json", {})
cfg.update({k: _saved[k] for k in cfg if k in _saved})  # token/actor/input are NOT read from data any more
leads = rd("leads.json", [])
st = {"dupes": 0, "lastAdd": 0, "runs": {"d": "", "n": 0}}
st.update(rd("state.json", {}))
saved_auto = st.get("auto", {})
st["auto"] = {"on": False, "iv": 15, "cap": 500, "fails": 0, "next": 0, "span": 1, **saved_auto}
run = {"busy": False, "stage": 0, "status": "", "runId": None, "startedAt": 0, "lastResult": None}
aborted = False
run_token = None   # token of the run in progress (kept out of `run`, which is sent to the browser)
logs = []
_lid = 0


def now_ms():
    return int(time.time() * 1000)


def save():
    wr("config.json", cfg)
    wr("state.json", st)


def log(msg, c=""):
    global _lid
    with lock:
        _lid += 1
        logs.append({"id": _lid, "t": now_ms(), "m": msg, "c": c})
        del logs[:-100]
    print(datetime.now().isoformat(timespec="seconds"), msg, flush=True)


def clamp(v, a, b, d):
    try:
        v = float(v)
        if v != v or v in (float("inf"), float("-inf")):
            v = d
    except (TypeError, ValueError):
        v = d
    return max(a, min(b, v))


if saved_auto.get("scheduleVersion") != 2:
    st["auto"]["iv"] = 15
st["auto"]["unit"] = "seconds"
st["auto"]["scheduleVersion"] = 2
st["auto"].pop("mr", None)
st["auto"].pop("mf", None)


# ---------- helpers ----------
def flat(o, p="", out=None):
    out = {} if out is None else out
    for k, v in o.items():
        if isinstance(v, dict):
            flat(v, p + k + ".", out)
        elif isinstance(v, list):
            out[p + k] = ", ".join(json.dumps(x, ensure_ascii=False) if isinstance(x, (dict, list)) else str(x) for x in v)
        else:
            out[p + k] = "" if v is None else v
    return out


def norm(v):
    return str(v).strip().lower()


_AUTO_KEYS = [re.compile(x, re.I) for x in (r"^emails?$", r"^linkedin_?url$")]


def key_of(r, m):
    if m == "__row":
        return json.dumps(r, ensure_ascii=False).lower()
    if m == "__auto":
        for rx in _AUTO_KEYS:
            k = next((k for k in r if rx.match(k.split(".")[-1]) and r[k]), None)
            if k:
                return k.split(".")[-1].lower() + ":" + norm(r[k])
        return json.dumps(r, ensure_ascii=False).lower()
    return norm(r[m]) if r.get(m) else None  # empty value in chosen column = never a duplicate


def dedupe(rows, m):
    seen, out = set(), []
    for r in rows:
        k = key_of(r, m)
        if k is None or k not in seen:
            seen.add(k)
            out.append(r)
    return out


def cols_of():
    seen = {}
    for r in leads:
        for k in r:
            seen[k] = 1
    return list(seen)


# ---------- harvest ----------
def harvest(src):
    global leads, aborted, run_token
    with lock:
        if run["busy"]:
            return False
        run.update(busy=True, stage=0, status="STARTING", startedAt=now_ms())
        aborted = False

    def fail(m):
        log(m, "e")
        run["lastResult"] = {"ok": False, "msg": m, "at": now_ms()}
        return False

    try:
        if not api.APIFY_TOKEN or not api.ACTOR_ID:
            return fail("Set APIFY_TOKEN and ACTOR_ID in api.py first")
        log("Starting %s (%s)" % (api.ACTOR_ID, src))
        max_items = st["auto"]["cap"] if src == "auto" else cfg["cap"]
        cap = int(clamp(max_items, 1, 5000, 500))
        used = set(rd("used_combos.json", []))
        dead = []                    # tokens whose credit finished during this harvest
        fetched = added = 0

        good = 0

        def store(items):            # saved immediately, so a later failure loses nothing
            global leads
            nonlocal fetched, added, good
            good += sum(1 for r in items if r.get("email") and str(r.get("emailStatus", "")).lower() in ("deliverable", "verified", "catch_all"))
            with lock:
                before = len(leads)
                leads = leads + items
                if cfg["autoDedupe"]:
                    leads = dedupe(leads, cfg["dedupeKey"])
                new = max(0, len(leads) - before)
                fetched += len(items)
                added += new
                st["lastAdd"] = added
                st["dupes"] += len(items) - new
                wr("leads.json", leads)

        def on_status(s):
            run["status"] = s

        api._spent.clear()
        out = False
        empty = 0
        for round_no in range(3):    # top up if some combinations returned fewer leads than asked
            if out or cap - fetched <= 0:
                break
            plan = api.plan_batches(cap - fetched, used)
            for n, (role, country, size) in enumerate(plan, 1):
                if out:
                    break
                if aborted:
                    raise api.ApifyError("Run aborted")
                log("Batch %d/%d: %s in %s (%d leads)" % (n, len(plan), role, country, size))
                if api.SEARCH_API_URL:
                    run["stage"], run["status"] = 1, "SEARCHING"
                    left = size
                    try:
                        while left > 0 and not aborted:
                            ask = min(100, left)
                            items, _ = api.search_page({**{k: v for k, v in api.batch_input(role, country, left).items() if k != "totalResults"}, "pageSize": ask})
                            before_add = added
                            store([flat(i) for i in items])
                            log("Asked %d, received %d, new %d" % (ask, len(items), added - before_add), "o")
                            left -= len(items)
                            if len(items) < ask:
                                break
                    except api.AllCreditsFinished:
                        if not fetched:
                            raise
                        out = True
                        break
                    used.add(role + "|" + country)
                    wr("used_combos.json", sorted(used))
                    continue
                left = size
                while left > 0:
                    try:
                        r0 = api.start_run(api.batch_input(role, country, left),
                                           on_retry=lambda m: log(m, "w"), skip=dead)
                    except api.AllCreditsFinished:
                        if fetched:
                            out = True
                            break
                        raise
                    tok = run_token = r0["_token"]
                    run["runId"], run["stage"], run["status"] = r0["id"], 1, "RUNNING"
                    log("Run started: %s (token ...%s)" % (r0["id"], tok[-4:]), "o")
                    try:
                        ds = api.wait_for_run(r0["id"], token=tok, should_abort=lambda: aborted, on_status=on_status)
                        run["stage"] = 2
                        got = [flat(i) for i in api.get_items(ds, left, tok)]
                        before_add = added
                        store(got)
                        log("Asked %d, received %d, new %d" % (left, len(got), added - before_add), "o")
                        if len(got) < left:
                            try:
                                note = api.get_run(r0["id"], tok).get("statusMessage")
                            except api.ApifyError:
                                note = None
                            log("Short result. Actor says: %s" % (note or "no message; check this run's log in Apify"), "w")
                        empty = 0 if got else empty + 1
                        if empty >= 2:
                            out = True
                            log("Stopped: 2 runs in a row returned nothing, to avoid paying for more empty runs", "w")
                        used.add(role + "|" + country)
                        wr("used_combos.json", sorted(used))
                        break
                    except api.CreditExhausted as e:
                        dead.append(tok)
                        log("Credit finished on token ...%s - switching to the next token" % tok[-4:], "w")
                        if e.dataset_id:
                            try:
                                part = [flat(i) for i in api.get_items(e.dataset_id, left, tok)]
                                store(part)
                                left -= len(part)
                            except api.ApifyError as e2:
                                log("Could not download partial items: %s" % e2, "w")
                if len(dead) >= len(api.API_TOKENS):
                    log("All API tokens are out of credit", "w")
                    out = True
                    break
        run["stage"] = 4
        log("Valid or catch-all emails: %d of %d fetched" % (good, fetched), "o")
        run["lastResult"] = {"ok": True, "msg": "+%d new" % st["lastAdd"], "at": now_ms()}
        log("Fetched %d items, %d new, %d duplicates dropped" % (fetched, added, fetched - added), "o")
        return True
    except Exception as e:
        return fail("Error: %s" % e)
    finally:
        with lock:
            run["busy"], run["runId"] = False, None
            save()


# ---------- auto-find (OpenStreetMap + company websites) ----------
MAX_SITES_PER_RUN = 80


def find_leads(src):
    """Search businesses, read their websites, append only new leads. Existing rows are never changed."""
    global leads, aborted
    with lock:
        if run["busy"]:
            return True
        run.update(busy=True, stage=1, status="SEARCHING", startedAt=now_ms())
        aborted = False
    opt = {"country": "", "type": "", "cap": 50, **rd("find.json", {})}
    added = visited = errors = 0
    ok, msg = True, ""
    try:
        used = set(rd("find_used.json", []))
        seen = set(rd("find_seen.json", []))
        with lock:
            have_mail = {norm(r["email"]) for r in leads if r.get("email")}
            have_site = {norm(r["companyDomain"]) for r in leads if r.get("companyDomain")}
        for item in discover.plan(opt["country"], opt["type"], used)[:6]:
            if aborted or added >= opt["cap"] or visited >= MAX_SITES_PER_RUN:
                break
            log("Searching %s in %s, %s" % (item[4], item[1], item[0]))
            try:
                found = discover.search(item)
            except Exception as e:
                errors += 1
                log("Search failed: %s" % e, "e")
                if errors >= 2:
                    break
                continue
            todo = []
            for b in found:
                k = b["domain"] or b["email"]
                if k not in seen and b["domain"] not in have_site and b["email"] not in have_mail:
                    todo.append(b)
            log("%d businesses listed, %d new to you" % (len(found), len(todo)), "o")
            finished = True
            for b in todo:
                if aborted or added >= opt["cap"] or visited >= MAX_SITES_PER_RUN:
                    finished = False
                    break
                k = b["domain"] or b["email"]
                if k in seen:
                    continue
                run["status"] = "READING WEBSITES"
                visited += 1
                try:
                    rows = discover.leads_for(b)
                except Exception as e:
                    log("%s: %s" % (k, e), "w")
                    rows = []
                seen.add(k)
                new = []
                with lock:
                    for r in rows:
                        if norm(r["email"]) not in have_mail and added < opt["cap"]:
                            have_mail.add(norm(r["email"]))
                            new.append(r)
                            added += 1
                    if new:
                        leads = leads + new
                        wr("leads.json", leads)
                    wr("find_seen.json", sorted(seen))
                if new:
                    log("%s: %d new lead(s)" % (k, len(new)), "o")
            if finished:
                used.add(discover.key(item))
                wr("find_used.json", sorted(used))
        if errors and not visited:
            ok, msg = False, "Could not reach the business search service"
    except Exception as e:
        ok, msg = False, "Error: %s" % e
    finally:
        st["lastAdd"] = added
        log(msg or "Auto-find done: %d new leads from %d businesses" % (added, visited), "o" if ok else "e")
        run.update(busy=False, stage=4 if ok else 0, lastResult={"ok": ok, "msg": msg or "+%d new" % added, "at": now_ms()})
        save()
    return ok


def find_options(body):
    o = {"country": "", "type": "", "cap": 50, **rd("find.json", {})}
    if body.get("country", None) is not None:
        o["country"] = body["country"] if body["country"] in discover.CITIES else ""
    if body.get("type", None) is not None:
        o["type"] = body["type"] if body["type"] in discover.TYPES else ""
    if "cap" in body:
        o["cap"] = int(clamp(body["cap"], 1, 500, 50))
    wr("find.json", o)
    return o


# ---------- scheduler ----------
def jit(ms):
    return ms * (1 + random.random() * 0.1)


def sched(ms):
    st["auto"]["span"] = ms
    st["auto"]["next"] = now_ms() + ms
    save()


def scheduler():
    while True:
        time.sleep(1)
        try:
            a = st["auto"]
            if not a["on"] or run["busy"] or now_ms() < a["next"]:
                continue
            ok = find_leads("auto") if a.get("source") == "find" else harvest("auto")
            if not a["on"]:
                continue
            if ok:
                a["fails"] = 0
                sched(a["iv"] * 1000)
            else:
                a["fails"] += 1
                w = min(a["iv"] * 1000 * 2 ** min(a["fails"], 20), 6 * 3600e3)
                sched(jit(w))
                log("Back-off: next attempt in %d seconds" % round(w / 1000), "w")
        except Exception as e:  # never let the scheduler thread die
            log("Scheduler error: %s" % e, "e")


# ---------- export ----------
def build_export(f, c, rows):
    if f == "json":
        return json.dumps([{k: r.get(k, "") for k in c} for r in rows], indent=2, ensure_ascii=False)
    d = "\t" if f == "tsv" else ","

    def q(v):
        v = "" if v is None else str(v)
        return re.sub(r"[\t\n\r]+", " ", v) if f == "tsv" else '"' + v.replace('"', '""') + '"'

    lines = [d.join(q(k) for k in c)] + [d.join(q(r.get(k)) for k in c) for r in rows]
    return ("﻿" if f == "csv" else "") + "\n".join(lines)


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body, headers=None):
        data = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
        h = {"Content-Type": "application/json", **(headers or {})}
        self.send_response(code)
        for k, v in h.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("Body too large")
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise ValueError("Bad JSON")

    def handle_any(self):
        try:
            u = urlparse(self.path)
            p, qs = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
            if not p.startswith("/api/"):
                if p != "/":
                    return self.send(404, {"error": "Not found"})
                with open(os.path.join(BASE, "public", "index.html"), "rb") as f:
                    html = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if KEY and (self.headers.get("x-key") or qs.get("key")) != KEY:
                return self.send(401, {"error": "Access key required"})
            body = self.body() if self.command in ("POST", "PUT") else {}
            route = self.command + " " + p
            self.route(route, qs, body)
        except Exception as e:
            self.send(500, {"error": str(e)})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def route(self, route, qs, body):
        global leads, aborted
        a = st["auto"]
        if route == "GET /api/state":
            return self.send(200, {
                "now": now_ms(),
                "cfg": {"actor": api.ACTOR_ID, "cap": cfg["cap"], "autoDedupe": cfg["autoDedupe"],
                        "dedupeKey": cfg["dedupeKey"], "hasToken": bool(api.APIFY_TOKEN),
                        "keyCount": len(api.API_TOKENS)},
                "run": run, "logs": logs[-60:],
                "stats": {"total": len(leads), "lastAdd": st["lastAdd"], "dupes": st["dupes"]},
                "auto": a})

        if route == "GET /api/credits":
            c = api.credit_summary()
            c["rest"] = bool(api.SEARCH_API_URL)
            return self.send(200, c)

        if route == "POST /api/config":
            with lock:
                if "cap" in body:
                    cfg["cap"] = int(clamp(body["cap"], 1, 5000, 500))
                if isinstance(body.get("autoDedupe"), bool):
                    cfg["autoDedupe"] = body["autoDedupe"]
                if isinstance(body.get("dedupeKey"), str):
                    cfg["dedupeKey"] = body["dedupeKey"]
                save()
            return self.send(200, {"ok": True})

        if route == "POST /api/test":
            if not api.APIFY_TOKEN:
                return self.send(400, {"error": "Set APIFY_TOKEN in api.py first"})
            user = api.whoami()
            try:
                usage = api.check_usage()
            except Exception:
                usage = None
            ok = api.actor_exists() if api.ACTOR_ID else None
            token_usage = api.usage_all()
            known_balances = [u["remaining"] for _, u in token_usage
                              if isinstance(u, dict) and u["remaining"] is not None]
            credits = {
                "keyCount": len(api.API_TOKENS),
                "remainingUsd": round(sum(known_balances), 2),
                "unknownKeyCount": max(0, len(api.API_TOKENS) - len(known_balances)),
            }
            log("Token verified" + (" - actor not found" if ok is False else ""), "w" if ok is False else "o")
            for name, u in token_usage:
                log("Token %s: %s" % (name, u if isinstance(u, str) else
                    "remaining $%s%s" % ("?" if u["remaining"] is None else "%.2f" % u["remaining"],
                                         " (FINISHED)" if u["exhausted"] else "")))
            return self.send(200, {"user": user, "actorOk": ok, "usage": usage, "credits": credits})

        if route == "POST /api/harvest":
            if run["busy"]:
                return self.send(409, {"error": "A run is already in progress"})
            threading.Thread(target=harvest, args=("manual",), daemon=True).start()
            return self.send(202, {"ok": True})

        if route == "GET /api/find":
            return self.send(200, {**find_options({}), "source": a.get("source", "apify"),
                                   "countries": list(discover.CITIES), "types": list(discover.TYPES)})

        if route == "POST /api/find/options":
            return self.send(200, find_options(body))

        if route == "POST /api/find":
            if run["busy"]:
                return self.send(409, {"error": "A run is already in progress"})
            find_options(body)
            threading.Thread(target=find_leads, args=("manual",), daemon=True).start()
            return self.send(202, {"ok": True})

        if route == "POST /api/auto/source":
            with lock:
                a["source"] = "find" if body.get("source") == "find" else "apify"
                save()
            return self.send(200, {"source": a["source"]})

        if route == "POST /api/abort":
            aborted = True
            rid = run["runId"]
            if rid:
                try:
                    api.abort_run(rid, run_token)
                    log("Abort sent", "w")
                except Exception as e:
                    log("Abort failed: %s" % e, "e")
            return self.send(200, {"ok": True})

        if route == "GET /api/leads":
            q = (qs.get("q") or "").lower()
            lim = int(clamp(qs.get("limit"), 1, 1000, 200))
            with lock:
                snap = leads
            f = [r for r in reversed(snap) if not q or any(q in str(v).lower() for v in r.values())]
            req = int(clamp(qs.get("offset"), 0, max(0, len(f) - 1), 0))
            off = req // lim * lim
            return self.send(200, {"total": len(snap), "filtered": len(f), "offset": off,
                                   "rows": f[off:off + lim], "cols": cols_of()})

        if route == "POST /api/dedupe":
            with lock:
                b = len(leads)
                leads = dedupe(leads, body.get("key") or cfg["dedupeKey"])
                n = b - len(leads)
                st["dupes"] += n
                wr("leads.json", leads)
                save()
            log("Removed %d duplicate rows" % n, "o")
            return self.send(200, {"removed": n})

        if route == "DELETE /api/leads":
            with lock:
                leads = []
                st["dupes"] = st["lastAdd"] = 0
                wr("leads.json", leads)
                save()
            log("Cleared all leads", "w")
            return self.send(200, {"ok": True})

        if route == "GET /api/export":
            f = qs.get("format") if qs.get("format") in ("csv", "json", "tsv") else "csv"
            limit = qs.get("limit", "all")
            export_leads = leads
            if limit != "all":
                try:
                    count = int(limit)
                    if count > 0:
                        export_leads = leads[-count:]
                except ValueError:
                    pass
            allc = cols_of()
            try:
                c = json.loads(qs.get("cols", ""))
            except ValueError:
                c = None
            c = [x for x in c if x in allc] if isinstance(c, list) else allc
            name = re.sub(r"[^\w.-]+", "_", qs.get("name") or "leads")
            log("Exported %d rows as %s" % (len(export_leads), f.upper()), "o")
            ctype = "application/json" if f == "json" else "text/plain"
            return self.send(200, build_export(f, c, export_leads), {
                "Content-Type": ctype + "; charset=utf-8",
                "Content-Disposition": 'attachment; filename="%s.%s"' % (name, f)})

        if route == "POST /api/auto/start":
            if a.get("source") != "find" and (not api.APIFY_TOKEN or not api.ACTOR_ID):
                return self.send(400, {"error": "Set APIFY_TOKEN and ACTOR_ID in api.py first"})
            a.update(iv=int(clamp(body.get("iv"), 5, 86400, 15)),
                     cap=int(clamp(body.get("cap"), 1, 5000, a.get("cap", 500))),
                     fails=0, on=True, unit="seconds")
            sched(1500 if body.get("first") else a["iv"] * 1000)
            log("Automation started: every %d seconds; runs until stopped" % a["iv"], "o")
            return self.send(200, {"ok": True})

        if route == "POST /api/auto/stop":
            a["on"] = False
            save()
            log("Automation stopped", "w")
            return self.send(200, {"ok": True})

        self.send(404, {"error": "Not found"})


if __name__ == "__main__":
    threading.Thread(target=scheduler, daemon=True).start()
    if st["auto"]["on"]:
        sched(5000)
        log("Server restarted - automation resumed", "o")
    print("Leads Harvester running at http://%s:%d" % ("localhost" if HOST == "0.0.0.0" else HOST, PORT))
    if HOST != "127.0.0.1" and not KEY:
        print("WARNING: exposed to the network without ACCESS_KEY. Set ACCESS_KEY to protect it.")
    try:
        ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
