# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Two components:

1. **Price fetcher** (`scrape_prices.py`) — Fetches shipping price breakdowns from the Qwintry calculator API (`POST q3-api.qwintry.com/ru/frontend/calculator/calculate`). Iterates over city/weight combinations using thread pool and writes detailed per-method pricing (доставка, обработка, комиссия, итого) to `prices.csv`.

2. **Web app** (`server.py`) — Flask server with a vanilla JS frontend for managing a product catalog and shopping cart. Calculates shipping costs using scraped Qwintry data and supports USD/RUB conversion via CBR API.

## Setup

```bash
pyenv activate qwintry          # Python 3.12.7 virtualenv
pip install -r requirements.txt  # flask, requests
```

## Run

```bash
python scrape_prices.py   # outputs prices.csv
python server.py          # web UI at http://localhost:5001
```

## Data files

- `prices.csv` — Qwintry shipping prices fetched via API (city × weight × method). Columns: warehouse, country, city, weight_kg, then `{method}_{field}` for each delivery method (field = доставка/обработка/комиссия/итого).
- `catalog.json` — persisted product catalog (id, name, url, price_usd, weight, weight_unit).
- `cart.json` — persisted shopping cart (catalog_id, qty).

## Web app details

- Flask backend serves a single-page HTML UI from `templates/index.html`.
- API routes under `/api/`: catalog CRUD, cart CRUD, shipping lookup, exchange rate, price refresh.
- Shipping lookup rounds cart weight up to nearest 0.1 kg and finds the closest row in `prices.csv` for the selected city.
- Exchange rate fetched from `cbr-xml-daily.ru`, cached 1 hour in memory.
- "Обновить таблицу цен" button runs the scraper as a subprocess.

## Price fetcher details

- Uses `POST q3-api.qwintry.com/ru/frontend/calculator/calculate` — no auth required.
- Request payload: `{hub, weight, country, city, itemsCost, dimensions, ...}`. City can be a name string (e.g. "Москва").
- Response contains `costs` dict with all available shipping methods, each with full cost breakdown (shippingCost, packingCost, gatewayFee, totalCost, customsFeeDetail).
- Uses ThreadPoolExecutor (10 workers) — fetches all 200 city×weight combos in ~15 seconds.
