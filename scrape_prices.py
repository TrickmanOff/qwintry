"""
Fetch shipping prices from the Qwintry calculator API.

Warehouse: DE1 → Country: RU → cities [Москва, Хабаровск]
Weight 0.1–10.0 kg (step 0.1).

Uses the Qwintry API directly instead of browser scraping.
"""

import asyncio
import csv
import logging

import aiohttp

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(__name__)

API_URL = "https://q3-api.qwintry.com/ru/frontend/calculator/calculate"
HUB = "DE1"
WEIGHT_MIN = 0.1
WEIGHT_MAX = 10.0
WEIGHT_STEP = 0.1
CONCURRENCY = 20

OUTPUT_FILE = "prices.csv"

CITIES = ["Москва", "Хабаровск"]


def weight_range() -> list[float]:
    weights = []
    w = WEIGHT_MIN
    while w <= WEIGHT_MAX + 0.001:
        weights.append(round(w, 1))
        w += WEIGHT_STEP
    return weights


async def fetch_price(session: aiohttp.ClientSession, sem: asyncio.Semaphore, city: str, weight: float) -> dict | None:
    payload = {
        "hub": HUB,
        "weight": str(weight),
        "weightMeasurement": "kg",
        "dimensionsMeasurement": "cm",
        "country": "RU",
        "insurance": None,
        "dimensions": "1x1x1",
        "itemsCost": "1",
        "city": city,
        "zip": "",
        "advancedMode": False,
        "source": "calc",
        "countryName": "Россия",
        "accusativeCountryName": "Россию",
    }
    try:
        async with sem:
            async with session.post(API_URL, json=payload) as resp:
                resp.raise_for_status()
                data = await resp.json()
    except Exception as e:
        log.error("%s — %s kg: FAILED — %s", city, weight, e)
        return None

    row = {
        "warehouse": "США",
        "country": "Россия",
        "city": city,
        "weight_kg": f"{weight:.1f}",
    }

    for method_data in data.get("costs", {}).values():
        cost = method_data.get("cost", {})
        label = cost.get("label", "")
        if not label:
            continue
        row[f"{label}_доставка"] = f"${cost.get('shippingCost', 0):.2f}"
        row[f"{label}_обработка"] = f"${cost.get('packingCost', 0):.2f}"
        row[f"{label}_комиссия"] = f"${cost.get('gatewayFee', 0):.2f}"
        row[f"{label}_итого"] = f"${cost.get('totalCost', 0):.2f}"

    summary = {k.replace("_итого", ""): v for k, v in row.items() if k.endswith("_итого")}
    log.info(
        "%s — %s kg: %s",
        city, f"{weight:.1f}",
        ", ".join(f"{k}={v}" for k, v in summary.items()),
    )
    return row


def load_existing_rows() -> tuple[list[dict], set[tuple[str, str]]]:
    rows = []
    seen = set()
    try:
        with open(OUTPUT_FILE, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
                seen.add((row.get("city", ""), row.get("weight_kg", "")))
    except FileNotFoundError:
        pass
    return rows, seen


def save_rows(rows: list[dict]):
    all_cols: set[str] = set()
    for row in rows:
        all_cols.update(row.keys())
    base_cols = ["warehouse", "country", "city", "weight_kg"]
    extra_cols = sorted(all_cols - set(base_cols))
    fieldnames = base_cols + extra_cols
    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


async def main():
    existing_rows, seen = load_existing_rows()
    if seen:
        log.info("Loaded %d existing rows, %d unique city+weight combos", len(existing_rows), len(seen))

    weights = weight_range()

    tasks = []
    for city in CITIES:
        for w in weights:
            weight_key = f"{w:.1f}"
            if (city, weight_key) in seen:
                continue
            tasks.append((city, w))

    if not tasks:
        log.info("Nothing to fetch — all %d combos already present", len(seen))
        return

    log.info("%d tasks to fetch", len(tasks))

    sem = asyncio.Semaphore(CONCURRENCY)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        results = await asyncio.gather(
            *(fetch_price(session, sem, city, w) for city, w in tasks)
        )

    all_rows = list(existing_rows)
    all_rows.extend(r for r in results if r)

    save_rows(all_rows)
    log.info("Done. Saved %d rows to %s (%d new)", len(all_rows), OUTPUT_FILE, len(results))


if __name__ == "__main__":
    asyncio.run(main())
