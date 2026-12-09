"""Collect contacts published on company websites you list. Standard library only, no API credits."""
import html, ipaddress, re, socket, time, urllib.request
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

UA = "LeadsHarvesterSiteCollector/1.0"
COLUMNS = ("firstName lastName fullName title position seniority functions functional email emailStatus phone "
           "linkedinUrl personCity personState personCountry companyName companyDomain companyIndustry companyCity "
           "companyState companyCountry companyDescription companyLinkedinUrl companySize companySizeRange "
           "companySpecialties technologies annualRevenue totalFunding fundingStage companyAudience foundedYear rowType").split()
BLOCKED = ("goodfirms.co", "clutch.co", "linkedin.com", "google.com", "facebook.com", "indiamart.com")  # directories / platforms
PATHS = ("/", "/contact", "/contact-us", "/about", "/about-us", "/team")
FREE_MAIL = ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com")


def clean_domain(line):
    d = line.strip().lower()
    d = (urlparse(d if "//" in d else "//" + d).hostname or "")
    d = d[4:] if d.startswith("www.") else d
    return d if "." in d and not any(d == b or d.endswith("." + b) for b in BLOCKED) else ""


def public(host):
    try:
        return all(ipaddress.ip_address(a[4][0]).is_global for a in socket.getaddrinfo(host, 443))
    except (OSError, ValueError):
        return False


def fetch(url):
    """Return (final_url, text) or (url, '')."""
    if not public(urlparse(url).hostname or ""):
        return url, ""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=15) as r:
            return r.geturl(), r.read(1_500_000).decode("utf-8", "replace")
    except Exception:
        return url, ""


def collect(domain):
    """One row per email found on the site. Pages disallowed by robots.txt are skipped."""
    base = "https://" + domain
    rules = RobotFileParser()
    rules.parse(fetch(base + "/robots.txt")[1].splitlines())
    found, name, desc, linkedin = {}, domain, "", ""
    for path in PATHS:
        url = urljoin(base, path)
        if not rules.can_fetch(UA, url):
            continue
        final, page = fetch(url)
        time.sleep(1)                                   # be gentle with small sites
        host = (urlparse(final).hostname or "").replace("www.", "", 1)
        if not page or host != domain:
            continue
        text = html.unescape(page)
        if path == "/":
            t = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
            m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)', text, re.I)
            name = re.split(r"\s[|\-–—]\s", t.group(1).strip())[0][:120] if t else domain
            desc = m.group(1)[:500] if m else ""
        li = re.search(r"https?://(?:www\.)?linkedin\.com/company/[\w\-%.]+", text)
        linkedin = linkedin or (li.group(0) if li else "")
        phone = re.search(r'href=["\']tel:([+\d\s().-]{7,20})', text)
        for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
            e = e.lower().strip(".")
            d = e.split("@")[1]
            if d == domain or d.endswith("." + domain) or d in FREE_MAIL:
                found.setdefault(e, (final, phone.group(1).strip() if phone else ""))
    return [{**{c: "" for c in COLUMNS}, "email": e, "emailStatus": "unverified", "phone": p,
             "companyName": name, "companyDomain": domain, "companyDescription": desc,
             "companyLinkedinUrl": linkedin, "rowType": "website", "sourceUrl": src}
            for e, (src, p) in found.items()]
