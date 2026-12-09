"""Find businesses automatically in OpenStreetMap, then read each one's own website. No API key, no cost.
Data (c) OpenStreetMap contributors, ODbL: https://www.openstreetmap.org/copyright
"""
import json, os, random, re, urllib.parse, urllib.request

import sitecollector

# Commercial use allowed: https://overpass.private.coffee/  (be gentle; add your contact to USER_AGENT)
OVERPASS_URL = os.environ.get("OVERPASS_URL", "https://overpass.private.coffee/api/interpreter")
USER_AGENT = os.environ.get("OSM_USER_AGENT", "LeadsHarvester/1.0 (small business lead research)")

# business type -> OpenStreetMap filter. Add your own here.
TYPES = {
    "IT and software companies": '["office"~"^(it|software)$"]',
    "Marketing and advertising agencies": '["office"~"^(advertising_agency|marketing)$"]',
    "Consulting firms": '["office"="consulting"]',
    "Real estate agencies": '["office"="estate_agent"]',
    "Accountants and law firms": '["office"~"^(accountant|lawyer)$"]',
    "Other companies": '["office"="company"]',
    "Clinics and dentists": '["amenity"~"^(clinic|dentist)$"]',
    "Hotels": '["tourism"="hotel"]',
}

# country -> [(city, latitude, longitude)]
CITIES = {
    "United States": [("New York", 40.74, -73.99), ("Austin", 30.27, -97.74), ("San Francisco", 37.78, -122.42), ("Chicago", 41.88, -87.63)],
    "United Kingdom": [("London", 51.51, -0.12), ("Manchester", 53.48, -2.24)],
    "Canada": [("Toronto", 43.65, -79.38), ("Vancouver", 49.26, -123.12)],
    "Australia": [("Sydney", -33.87, 151.21), ("Melbourne", -37.81, 144.96)],
    "India": [("Bengaluru", 12.97, 77.59), ("Pune", 18.52, 73.86), ("Mumbai", 19.08, 72.88), ("Delhi", 28.61, 77.21), ("Hyderabad", 17.41, 78.46)],
    "Germany": [("Berlin", 52.52, 13.40), ("Munich", 48.14, 11.58)],
    "France": [("Paris", 48.86, 2.35)], "Netherlands": [("Amsterdam", 52.37, 4.90)],
    "Spain": [("Madrid", 40.42, -3.70)], "Italy": [("Milan", 45.46, 9.19)],
    "Sweden": [("Stockholm", 59.33, 18.07)], "Switzerland": [("Zurich", 47.37, 8.54)],
    "Ireland": [("Dublin", 53.35, -6.26)], "Belgium": [("Brussels", 50.85, 4.35)],
    "Denmark": [("Copenhagen", 55.68, 12.57)], "Norway": [("Oslo", 59.91, 10.75)],
    "Finland": [("Helsinki", 60.17, 24.94)], "Poland": [("Warsaw", 52.23, 21.01)],
    "Portugal": [("Lisbon", 38.72, -9.14)], "Austria": [("Vienna", 48.21, 16.37)],
    "United Arab Emirates": [("Dubai", 25.20, 55.27)], "Saudi Arabia": [("Riyadh", 24.71, 46.68)],
    "Singapore": [("Singapore", 1.30, 103.85)], "Japan": [("Tokyo", 35.68, 139.76)],
    "South Africa": [("Cape Town", -33.92, 18.42)], "Brazil": [("Sao Paulo", -23.55, -46.63)],
    "Mexico": [("Mexico City", 19.43, -99.13)], "Israel": [("Tel Aviv", 32.08, 34.78)],
    "New Zealand": [("Auckland", -36.85, 174.76)], "Malaysia": [("Kuala Lumpur", 3.14, 101.69)],
}


def plan(country, kind, used):
    """All (country, city, lat, lon, type) not yet searched, shuffled."""
    countries = [country] if country in CITIES else list(CITIES)
    kinds = [kind] if kind in TYPES else list(TYPES)
    every = [(c, *city, k) for c in countries for city in CITIES[c] for k in kinds]
    free = [x for x in every if key(x) not in used]
    if not free:                                   # all searched: start again
        used.difference_update(key(x) for x in every)
        free = every
    random.shuffle(free)
    return free


def key(x):
    return "%s|%s" % (x[1], x[4])


def search(item):
    """Businesses with a website or email: [{domain, email, source, info}]."""
    country, city, lat, lon, kind = item
    box = "(%.3f,%.3f,%.3f,%.3f)" % (lat - .15, lon - .15, lat + .15, lon + .15)
    parts = "".join('nwr%s["%s"]%s;' % (TYPES[kind], tag, box)
                    for tag in ("website", "contact:website", "email", "contact:email"))
    data = urllib.parse.urlencode({"data": "[out:json][timeout:60];(%s);out tags 400;" % parts}).encode()
    req = urllib.request.Request(OVERPASS_URL, data=data, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=90) as r:
        elements = json.load(r).get("elements", [])
    out = []
    for e in elements:
        t = e.get("tags", {})
        get = lambda *names: next((t[n] for n in names if t.get(n)), "").split(";")[0].strip()
        domain = sitecollector.clean_domain(get("website", "contact:website"))
        email = get("email", "contact:email").lower()
        email = email if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", email) else ""
        if domain or email:
            out.append({"domain": domain, "email": email,
                        "source": "https://www.openstreetmap.org/%s/%s" % (e.get("type"), e.get("id")),
                        "info": {"companyName": get("name"), "phone": get("phone", "contact:phone"),
                                 "companyCity": get("addr:city") or city, "companyState": get("addr:state"),
                                 "companyCountry": country, "companyIndustry": kind,
                                 "companyLinkedinUrl": get("contact:linkedin")}})
    random.shuffle(out)
    return out


def leads_for(biz):
    """Rows in the same columns as Apify leads, one per email."""
    rows = sitecollector.collect(biz["domain"]) if biz["domain"] else []
    if biz["email"] and biz["email"] not in [r["email"] for r in rows]:
        rows.append({**{c: "" for c in sitecollector.COLUMNS}, "email": biz["email"], "emailStatus": "unverified",
                     "companyDomain": biz["domain"], "rowType": "website", "sourceUrl": biz["source"]})
    for r in rows:
        for k, v in biz["info"].items():
            if v and (k == "companyName" or not r.get(k)):
                r[k] = v
    return rows
