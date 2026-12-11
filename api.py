"""
api.py - everything that talks to Apify lives in this file.

Settings:

    API tokens    your Apify API token(s) (Apify Console -> Settings -> Integrations).
                  Put them in tokens.txt (one per line, git-ignored) or in $APIFY_TOKENS.
                  They are never stored in the code or in the database.
    ACTOR_ID      the actor to run       ("username/actor-name")
    ACTOR_INPUT   the actor's input JSON (Python dict - same keys as the actor's Input tab)

Standard library only (no pip install needed).
"""
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# ----------------------------------------------------------------------------
# SETTINGS  (edit here)
# ----------------------------------------------------------------------------
# Tokens are NOT stored in the code. Provide them either way:
#   1) environment variable (comma separated):  $env:APIFY_TOKENS="token1,token2"
#   2) a file named tokens.txt next to this file, one token per line (git-ignored)
# The first one that still has credit is used.
def parse_tokens(text):
    """Tokens from free text: one per line (or comma/space separated). Ignores blank lines, # comments,
    surrounding quotes and the placeholder from tokens.example.txt."""
    out = []
    for line in text.replace("\ufeff", "").splitlines():
        line = line.split("#", 1)[0]
        for t in line.replace(",", " ").replace(";", " ").split():
            t = t.strip("\"'")
            if t and "xxxx" not in t.lower() and t not in out:
                out.append(t)
    return out


def read_tokens_file(path):
    """Read tokens.txt whatever editor saved it (UTF-8, UTF-8 with BOM, or UTF-16 from Windows PowerShell)."""
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return parse_tokens(raw.decode("utf-16", "replace"))
    return parse_tokens(raw.decode("utf-8-sig", "replace"))


API_TOKENS = []
if os.environ.get("APIFY_TOKENS"):
    API_TOKENS = parse_tokens(os.environ["APIFY_TOKENS"].replace(",", "\n"))
else:
    _tf = os.environ.get("TOKENS_FILE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "tokens.txt")
    if os.path.exists(_tf):
        API_TOKENS = read_tokens_file(_tf)
APIFY_TOKEN = API_TOKENS[0] if API_TOKENS else ""  # currently active token (switched automatically by select_token)

ACTOR_ID = "pipelinelabs/lead-scraper-apollo-zoominfo-lusha-ppe"

ACTOR_INPUT = {
    "personTitleIncludes": [
        "CEO",
        "Founder",
        "Co-Founder",
        "Owner",
        "President",
        "Vice President",
        "Managing Director",
        "Executive Director",
        "CTO",
        "CFO",
        "COO",
        "CMO",
        "Chief Marketing Officer",
        "Chief Technology Officer",
        "Chief Information Officer",
        "Chief Information Security Officer",
        "Chief Product Officer",
        "Chief Revenue Officer",
        "Chief Operating Officer",

        "VP of Sales",
        "VP of Marketing",
        "VP of Engineering",
        "VP of Technology",
        "VP of Product",
        "VP of Operations",
        "VP of Business Development",
        "Head of Sales",
        "Head of Marketing",
        "Head of Growth",
        "Head of Engineering",
        "Head of Technology",
        "Head of IT",
        "Head of Product",
        "Head of Development",
        "Head of Human Resources",

        "Director of Sales",
        "Director of Marketing",
        "Director of Engineering",
        "Director of Software Engineering",
        "Director of Technology",
        "Director of IT",
        "Director of Product",
        "Director of Operations",
        "Director of Business Development",

        "Software Developer",
        "Senior Software Developer",
        "Junior Software Developer",
        "Full Stack Developer",
        "Frontend Developer",
        "Backend Developer",
        "Web Developer",
        "Senior Web Developer",
        "Python Developer",
        "Java Developer",
        "JavaScript Developer",
        "React Developer",
        "Node.js Developer",
        "PHP Developer",
        "Django Developer",
        ".NET Developer",
        "Mobile App Developer",
        "Android Developer",
        "iOS Developer",
        "Flutter Developer",
        "Software Engineer",
        "Senior Software Engineer",
        "Principal Software Engineer",
        "Lead Software Engineer",
        "Staff Software Engineer",
        "Frontend Engineer",
        "Backend Engineer",
        "Full Stack Engineer",
        "DevOps Engineer",
        "Cloud Engineer",
        "Data Engineer",
        "Machine Learning Engineer",
        "AI Engineer",
        "QA Engineer",
        "Automation Engineer",
        "Test Engineer",
        "Security Engineer",
        "Systems Engineer",
        "Solutions Engineer",
        "Embedded Software Engineer",

        "IT Manager",
        "IT Director",
        "IT Administrator",
        "System Administrator",
        "Network Administrator",
        "Network Engineer",
        "Cloud Architect",
        "Software Architect",
        "Solutions Architect",
        "Technical Lead",
        "Tech Lead",
        "Engineering Manager",
        "Development Manager",

        "Product Manager",
        "Senior Product Manager",
        "Technical Product Manager",
        "Product Owner",
        "Project Manager",
        "Technical Project Manager",
        "Program Manager",
        "Scrum Master",
        "Business Analyst",
        "Data Analyst",
        "Business Intelligence Analyst",
        "Data Scientist",

        "UI Designer",
        "UX Designer",
        "UI/UX Designer",
        "Product Designer",
        "Graphic Designer",
        "Web Designer",
        "Creative Director",

        "Business Development Manager",
        "Business Development Executive",
        "Sales Manager",
        "Sales Director",
        "Account Executive",
        "Account Manager",
        "Marketing Manager",
        "Digital Marketing Manager",
        "Growth Manager",
        "SEO Manager",
        "Performance Marketing Manager",
        "Human Resources Manager",
        "HR Director",
        "Recruitment Manager",
        "Talent Acquisition Manager"
    ],
    "includeTitleVariants": True,
    "roleMatchMode": "any",
    "hasEmail": True,          # only pay for leads that have an email
    "emailStatusIncludes": ["verified"],   # ask for verified emails only
}

# ----------------------------------------------------------------------------
# RANDOM MIX  (each batch = 1 random job role + 1 random country)
# ----------------------------------------------------------------------------
COUNTRIES = [
    "United States", "United Kingdom", "Canada", "Australia", "India", "Germany", "France",
    "Netherlands", "Spain", "Italy", "Sweden", "Switzerland", "Ireland", "Belgium", "Denmark",
    "Norway", "Finland", "Poland", "Portugal", "Austria", "United Arab Emirates", "Saudi Arabia",
    "Singapore", "Japan", "South Africa", "Brazil", "Mexico", "Israel", "New Zealand", "Malaysia",
]
MAX_BATCHES = 10        # most role/country combinations in one harvest
MIN_BATCH_SIZE = 50     # smallest number of leads asked per combination


def plan_batches(cap, used):
    """Return [(role, country, size)] adding up to `cap`. `used` = set of "role|country" already done."""
    roles = ACTOR_INPUT["personTitleIncludes"]
    n = max(1, min(MAX_BATCHES, cap // MIN_BATCH_SIZE, len(roles), len(COUNTRIES)))
    free = [(r, c) for r in roles for c in COUNTRIES if r + "|" + c not in used]
    if len(free) < n:                    # everything has been tried: start over
        used.clear()
        free = [(r, c) for r in roles for c in COUNTRIES]
    random.shuffle(free)
    picks, seen_r, seen_c = [], set(), set()
    for r, c in free:                    # no repeated role or country inside one harvest
        if r not in seen_r and c not in seen_c:
            picks.append((r, c))
            seen_r.add(r)
            seen_c.add(c)
        if len(picks) == n:
            break
    size, extra = divmod(cap, len(picks))
    return [(r, c, size + (i < extra)) for i, (r, c) in enumerate(picks)]


def batch_input(role, country, size):
    return {**ACTOR_INPUT, "personTitleIncludes": [role],
            "personLocationCountryIncludes": [country], "totalResults": size}


# Paste the actor's REST API URL here (actor page -> Endpoints tab), without "/search".
# Empty = normal actor runs.
SEARCH_API_URL = os.environ.get("APIFY_SEARCH_URL", "https://pipelinelabs--lead-scraper-apollo-zoominfo-lusha-ppe.apify.actor")

API_BASE = os.environ.get("APIFY_API_BASE", "https://api.apify.com/v2")
POLL_SECONDS = 4                # how often a running actor is checked


# ----------------------------------------------------------------------------
# LOW LEVEL HTTP
# ----------------------------------------------------------------------------
class ApifyError(Exception):
    pass


def _request(path, method="GET", payload=None, tries=3, on_retry=None, token=None):
    """Call the Apify API and return the decoded JSON. Retries on 429 / 5xx / network errors."""
    token = token or APIFY_TOKEN
    if not token:
        raise ApifyError("No API token - set API_TOKENS at the top of api.py")
    url = path if path.startswith(("https://", "http://")) else API_BASE + path
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": "Bearer " + token}
    if data is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(1, tries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and attempt < tries:
                try:
                    wait = int(e.headers.get("Retry-After"))
                except (TypeError, ValueError):
                    wait = 2 ** attempt * 2
                if on_retry:
                    on_retry("Apify returned %d, retrying in %ds" % (e.code, wait))
                time.sleep(wait)
                continue
            msg = "%d %s" % (e.code, e.reason)
            try:
                msg = json.loads(e.read().decode())["error"]["message"] or msg
            except Exception:
                pass
            raise ApifyError(msg)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < tries:
                time.sleep(2 * attempt)
                continue
            raise ApifyError("Cannot reach Apify: %s" % e)


def _actor_path(actor_id=None):
    return (actor_id or ACTOR_ID).strip().replace("/", "~")


# ----------------------------------------------------------------------------
# PUBLIC API  (used by server.py)
# ----------------------------------------------------------------------------
def whoami():
    """Verify the token. Returns the Apify username / email."""
    d = _request("/users/me")["data"]
    return d.get("username") or d.get("email")


def actor_exists():
    """True if ACTOR_ID can be found with this token."""
    try:
        _request("/acts/" + _actor_path(), tries=1)
        return True
    except ApifyError:
        return False


MIN_CREDIT_USD = 0.01   # a token with less than this left counts as "credit finished"

_CREDIT_WORDS = ("monthly usage", "usage limit", "usage hard limit", "credit", "payment required",
                 "insufficient", "not enough", "exceed your", "billing")


class CreditExhausted(ApifyError):
    """A token ran out of credit in the middle of a run.
    .dataset_id lets the caller still download what was scraped before it stopped."""
    def __init__(self, msg, dataset_id=None, token=None):
        ApifyError.__init__(self, msg)
        self.dataset_id = dataset_id
        self.token = token


class AllCreditsFinished(ApifyError):
    """Every token in API_TOKENS is out of credit."""


def _is_credit_error(e, token):
    """True only if the failure is because this token's credit / monthly limit is used up."""
    m = str(e).lower()
    if any(k in m for k in _CREDIT_WORDS):
        return True
    return is_credit_finished(token)      # double-check with the limits API


def start_run(actor_input=None, on_retry=None, skip=()):
    """Start the actor with the first token that still has credit.

    Tokens are tried in API_TOKENS order. A token is skipped ONLY when its credit is finished
    (limits API says so, or Apify refuses the run for credit reasons). Any other error is raised
    as it is. `skip` = tokens already known to be finished (e.g. one that just died mid-run).
    The returned run dict has run["_token"] = the token that started it.
    Raises AllCreditsFinished when no token has credit left.
    """
    global APIFY_TOKEN
    body = ACTOR_INPUT if actor_input is None else actor_input
    finished, unusable = [], []
    for t in API_TOKENS:
        if t in skip:
            finished.append(t)
            continue
        try:
            if check_usage(t)["exhausted"]:
                finished.append(t)
                continue
        except ApifyError as e:           # invalid / deleted token or network problem
            unusable.append("...%s: %s" % (t[-4:], e))
            continue
        try:
            run = _request("/acts/%s/runs" % _actor_path(), "POST", body, on_retry=on_retry, token=t)["data"]
        except ApifyError as e:
            if _is_credit_error(e, t):
                finished.append(t)
                continue                  # credit finished -> next token
            raise                         # any other error -> stop, do not switch
        APIFY_TOKEN = t
        run["_token"] = t
        return run
    msg = "All %d API tokens are out of credit" % len(API_TOKENS)
    if unusable:
        msg = "No token could start the run (%d out of credit; %s)" % (len(finished), "; ".join(unusable))
        if not finished:
            raise ApifyError(msg)
    raise AllCreditsFinished(msg)


def get_run(run_id, token=None):
    return _request("/actor-runs/" + run_id, token=token)["data"]


def abort_run(run_id, token=None):
    return _request("/actor-runs/%s/abort" % run_id, "POST", token=token)


def wait_for_run(run_id, token=None, should_abort=lambda: False, on_status=lambda s: None):
    """Block until the run finishes. Returns the default dataset id.
    Raises CreditExhausted if the run died because this token's credit ran out."""
    token = token or APIFY_TOKEN
    while True:
        time.sleep(POLL_SECONDS)
        if should_abort():
            raise ApifyError("Run aborted")
        run = get_run(run_id, token)
        on_status(run["status"])
        if run["status"] == "SUCCEEDED":
            return run["defaultDatasetId"]
        if run["status"] in ("FAILED", "ABORTED", "TIMED-OUT"):
            if should_abort():
                raise ApifyError("Run aborted")
            note = str(run.get("statusMessage") or "").lower()
            if any(k in note for k in _CREDIT_WORDS) or is_credit_finished(token):
                raise CreditExhausted("Credit finished during run (%s)" % run["status"],
                                      dataset_id=run.get("defaultDatasetId"), token=token)
            raise ApifyError("Actor run " + run["status"])


def get_items(dataset_id, limit=500, token=None):
    """Download up to `limit` result items from a dataset."""
    q = urllib.parse.urlencode({"clean": "true", "limit": int(limit)})
    return _request("/datasets/%s/items?%s" % (dataset_id, q), token=token)


def check_usage(token=None):
    """Usage of one token (default: the active one).

    Returns {"used", "limit", "remaining", "exhausted"} (numbers in USD, None if unknown).
    Raises ApifyError if the token is invalid or Apify is unreachable.
    """
    me = _request("/users/me", tries=1, token=token)["data"]   # 401 -> ApifyError => invalid / deleted token
    d = _request("/users/me/limits", tries=1, token=token).get("data", {})
    used = (d.get("current") or {}).get("monthlyUsageUsd")
    limit = (d.get("limits") or {}).get("maxMonthlyUsageUsd")
    remaining = None if used is None or limit is None else max(0.0, limit - used)
    return {"account": me.get("id") or me.get("username"), "used": used, "limit": limit, "remaining": remaining,
            "exhausted": remaining is not None and remaining <= MIN_CREDIT_USD}


def is_credit_finished(token=None):
    """True if this token's Apify credit / monthly limit is used up, otherwise False."""
    try:
        return check_usage(token)["exhausted"]
    except ApifyError:
        return False


def usage_all():
    """[(token_suffix, usage dict or error string)] for every token - handy for the Test button."""
    out = []
    for t in API_TOKENS:
        try:
            out.append(("..." + t[-4:], check_usage(t)))
        except ApifyError as e:
            out.append(("..." + t[-4:], "error: %s" % e))
    return out


_spent = set()


def search_page(body, skip=()):
    """One REST page (max 100 leads). Returns (items, token). Never auto-retried, to avoid paying twice."""
    for t in API_TOKENS:
        if t in skip or t in _spent:
            continue
        try:
            d = _request(SEARCH_API_URL.rstrip("/") + "/search", "POST", body, tries=1, token=t)
        except ApifyError as e:
            if _is_credit_error(e, t):
                _spent.add(t)             # skipped until this harvest ends
                continue
            raise
        return d.get("results") or [], t
    raise AllCreditsFinished("All API tokens are out of credit")


def credit_summary():
    """Credit of every key. Keys of the same account are counted once in the totals."""
    with ThreadPoolExecutor(8) as ex:
        def one(t):
            try:
                return check_usage(t)
            except ApifyError:
                return None
        res = list(ex.map(one, API_TOKENS))
    keys, acc = [], {}
    for t, u in zip(API_TOKENS, res):
        keys.append({"key": "..." + t[-4:], **{k: (u or {}).get(k) for k in ("limit", "used", "remaining")}})
        if u and u["remaining"] is not None:
            acc[u["account"] or t] = u
    return {"keyCount": len(API_TOKENS), "accounts": len(acc), "keys": keys,
            "unknown": sum(1 for u in res if not u or u["remaining"] is None),
            **{k: round(sum(u[k] for u in acc.values()), 2) for k in ("limit", "used", "remaining")}}
