# Leads Harvester

A small local web app that collects business leads (names, titles, emails, company info), de-duplicates them, and exports them as CSV / TSV / JSON. Pure Python standard library, with all data stored in a single **SQLite** file.

## Quick start

Requires **Python 3.9+**. There is nothing to install.

```bash
git clone https://github.com/kaushik00101/Leads-Harvester.git
cd Leads-Harvester
python server.py
```

Open <http://localhost:3000>. On first start the app creates `data/leads.db` by itself.

On macOS/Linux use `python3 server.py` if `python` is not Python 3. On Windows `py server.py` also works.

## Two ways to get leads

| | Apify API | Auto-find |
|---|---|---|
| Where | Harvest tab, "Harvest now" | Harvest tab, "Find leads" |
| Needs | An Apify token (see below) | Nothing |
| Cost | Apify credit | Free |
| Data | People with names and titles | Mostly company emails; person columns blank; unverified |

Automation tab: choose the source under "Automate using", then Start. Both sources save into the same database.

**Auto-find works out of the box.** The Apify harvest needs at least one token:

1. Copy `tokens.example.txt` to `tokens.txt`.
2. Put one Apify API token per line (Apify Console, Settings, Integrations). Any editor works; lines starting with `#` are ignored.
3. Restart the server. The Harvest tab's "Test connection" button shows how many keys were found and their credit.

When a key runs out of credit the app moves on to the next key by itself.

You can also pass tokens as an environment variable instead: `APIFY_TOKENS=token1,token2`.
`tokens.txt` is git-ignored, so your tokens are never committed.

## Where the data lives

Everything is in one SQLite file: **`data/leads.db`** (leads plus all settings and progress). It is git-ignored, so your leads are never pushed to GitHub. Back it up by copying that one file.

| Setting | Default | Purpose |
|---|---|---|
| `PORT` | `3000` | Port to listen on |
| `HOST` | `127.0.0.1` | Use `0.0.0.0` to expose on the network (then also set `ACCESS_KEY`) |
| `ACCESS_KEY` | empty | If set, API calls need this key |
| `DATA_DIR` | `./data` | Folder for the database |
| `LEADS_DB` | `<DATA_DIR>/leads.db` | Full path of the database file |
| `APIFY_TOKENS` | empty | Comma-separated Apify tokens (alternative to `tokens.txt`) |
| `OVERPASS_URL` | public instance | OpenStreetMap search service used by Auto-find |

### Upgrading from the old JSON version

If you have an older `data/` folder containing `leads.json`, `config.json`, and so on, keep it in `data/` and start the server. The first start converts everything into `data/leads.db` automatically:

- every lead is imported with all columns, values and order unchanged;
- the old JSON files are **never modified or deleted** (keep them as a backup);
- it runs only once, so restarting cannot create duplicates, and clearing leads later does not bring old ones back.

To check the conversion yourself:

```bash
python migrate_json_to_sqlite.py --verify-only
```

It compares every row and setting with the JSON files and exits with an error if anything differs.

## How Auto-find works

1. Searches OpenStreetMap (through overpass.private.coffee) for a business type in a city.
2. Reads each business's own website (home, contact, about, team), following robots.txt.
3. Adds only emails you do not already have. Existing leads are not changed.

It does not scrape GoodFirms, Clutch, Google Maps or LinkedIn.
A run stops at your lead limit, 80 businesses or 6 searches. It can take several minutes.

## Project layout

- `server.py`: web server, harvesting, Auto-find run, automation, export
- `db.py`: SQLite storage and the one-time JSON import
- `api.py`: Apify tokens, actor, filters
- `discover.py`: cities, business types (`TYPES`, `CITIES`) and search service (`OVERPASS_URL`)
- `sitecollector.py`: reads a company website
- `public/index.html`: the screen
- `migrate_json_to_sqlite.py`: optional manual convert and verify tool
- `tests/`: automated tests
- `data/`: your database (git-ignored)

## Development

```bash
python -m unittest discover -s tests -v
```

CI runs the same tests on Linux and Windows for Python 3.9, 3.12 and 3.13.

## Troubleshooting

- Read the Activity box first.
- "Search failed": check your internet connection; the free service may be busy, so retry later or set `OVERPASS_URL`.
- "Add your Apify token(s) to tokens.txt": see the token steps above.
- Few leads: many businesses publish no email. Try another country or type.
- Restart the server after changing `.py` files.
- "database is locked": make sure only one copy of the server uses the same `data/leads.db`.

## Use responsibly

Verify emails before sending, follow the email and privacy laws where recipients live, and include an opt-out.
Credit "OpenStreetMap contributors" if you share the data. Never commit `tokens.txt` or `data/`: they contain your API tokens and your leads.
