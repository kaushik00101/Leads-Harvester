# Leads Harvester

## Run
Python 3.9+, no pip install. `python server.py`, then open http://localhost:3000

## Two ways to get leads
| | Apify API | Auto-find |
|---|---|---|
| Where | Harvest tab, "Harvest now" | Harvest tab, "Find leads" |
| Cost | Apify credit | Free |
| Data | People with names and titles | Mostly company emails; person columns blank; unverified |

Automation tab: choose the source under "Automate using", then Start. Both save to `data/leads.json`.

## How Auto-find works
1. Searches OpenStreetMap (through overpass.private.coffee) for a business type in a city.
2. Reads each business's own website (home, contact, about, team), following robots.txt.
3. Adds only emails you do not already have. Existing leads are not changed.

It does not scrape GoodFirms, Clutch, Google Maps or LinkedIn.
A run stops at your lead limit, 80 businesses or 6 searches. It can take several minutes.

## Files
- `server.py`: web server, harvesting, Auto-find run, automation, export
- `api.py`: Apify tokens, actor, filters
- `discover.py`: cities, business types (`TYPES`, `CITIES`) and search service (`OVERPASS_URL`)
- `sitecollector.py`: reads a company website
- `public/index.html`: the screen
- `data/`: your leads and settings. Back it up. Deleting `find_seen.json` and `find_used.json` searches everything again

## Troubleshooting
- Read the Activity box first
- "Search failed": check internet; the free service may be busy, so retry later or set `OVERPASS_URL`
- Few leads: many businesses publish no email. Try another country or type
- Restart the server after changing .py files

## Use responsibly
Verify emails before sending, follow the email and privacy laws where recipients live, and include an opt-out.
Credit "OpenStreetMap contributors" if you share the data. Keep this folder private: it contains your tokens.
