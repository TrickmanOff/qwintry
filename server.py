"""
Qwintry shopping cart server.

Manages a product catalog and shopping cart with shipping cost calculation
based on scraped Qwintry price data.
"""

import csv
import json
import math
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Flask, Response, jsonify, render_template, request

app = Flask(__name__)

BASE_DIR = Path(__file__).parent
CATALOG_FILE = BASE_DIR / "catalog.json"
CART_FILE = BASE_DIR / "cart.json"
PRICES_FILE = BASE_DIR / "prices.csv"

OZ_TO_KG = 0.0283495

prices_data: list[dict] = []
exchange_rate_cache: dict = {"rate": None, "fetched_at": 0}


def load_json(path: Path) -> list[dict]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return []


def save_json(path: Path, data: list[dict]):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_catalog() -> list[dict]:
    return load_json(CATALOG_FILE)


def save_catalog(catalog: list[dict]):
    save_json(CATALOG_FILE, catalog)


def load_cart() -> list[dict]:
    return load_json(CART_FILE)


def save_cart(cart: list[dict]):
    save_json(CART_FILE, cart)


def load_prices():
    global prices_data
    prices_data = []
    if not PRICES_FILE.exists():
        return
    with open(PRICES_FILE, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            prices_data.append(row)


def weight_to_kg(weight: float, unit: str) -> float:
    if unit == "oz":
        return weight * OZ_TO_KG
    return weight


def lookup_shipping(weight_kg: float, city: str) -> dict[str, str]:
    if not prices_data:
        return {}
    rounded = math.ceil(weight_kg * 10) / 10
    rounded = max(rounded, 0.1)
    best_row = None
    best_diff = float("inf")
    for row in prices_data:
        if row.get("city") != city:
            continue
        row_w = float(row.get("weight_kg", 0))
        diff = abs(row_w - rounded)
        if diff < best_diff:
            best_diff = diff
            best_row = row
    if not best_row:
        return {}
    methods = {}
    for key, val in best_row.items():
        if key.endswith("_итого") and val:
            method_name = key[: -len("_итого")]
            methods[method_name] = val
    return methods


def get_available_cities() -> list[str]:
    cities = set()
    for row in prices_data:
        c = row.get("city")
        if c:
            cities.add(c)
    return sorted(cities)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/prices")
def prices_page():
    return render_template("prices.html")


@app.route("/api/catalog", methods=["GET"])
def api_catalog_list():
    return jsonify(load_catalog())


@app.route("/api/catalog", methods=["POST"])
def api_catalog_add():
    data = request.json
    catalog = load_catalog()
    max_id = max((item["id"] for item in catalog), default=0)
    item = {
        "id": max_id + 1,
        "url": data["url"],
        "price_usd": float(data["price_usd"]),
        "weight": float(data["weight"]),
        "weight_unit": data.get("weight_unit", "kg"),
        "name": data.get("name", ""),
        "price_rub": float(data["price_rub"]) if data.get("price_rub") else None,
    }
    catalog.append(item)
    save_catalog(catalog)
    return jsonify(item), 201


@app.route("/api/catalog/<int:item_id>", methods=["DELETE"])
def api_catalog_delete(item_id):
    catalog = load_catalog()
    catalog = [i for i in catalog if i["id"] != item_id]
    save_catalog(catalog)
    cart = load_cart()
    cart = [c for c in cart if c["catalog_id"] != item_id]
    save_cart(cart)
    return "", 204


@app.route("/api/catalog/<int:item_id>", methods=["PATCH"])
def api_catalog_update(item_id):
    data = request.json
    catalog = load_catalog()
    item = next((i for i in catalog if i["id"] == item_id), None)
    if not item:
        return jsonify({"error": "Item not found"}), 404
    for field in ("name", "url", "weight_unit"):
        if field in data:
            item[field] = data[field]
    for field in ("price_usd", "weight"):
        if field in data:
            item[field] = float(data[field])
    if "price_rub" in data:
        item["price_rub"] = float(data["price_rub"]) if data["price_rub"] else None
    save_catalog(catalog)
    return jsonify(item)


@app.route("/api/cart", methods=["GET"])
def api_cart_list():
    return jsonify(load_cart())


@app.route("/api/cart", methods=["POST"])
def api_cart_add():
    data = request.json
    catalog_id = int(data["catalog_id"])
    catalog = load_catalog()
    item = next((i for i in catalog if i["id"] == catalog_id), None)
    if not item:
        return jsonify({"error": "Item not found"}), 404
    cart = load_cart()
    existing = next((c for c in cart if c["catalog_id"] == catalog_id), None)
    if existing:
        existing["qty"] += 1
    else:
        cart.append({"catalog_id": catalog_id, "qty": 1})
    save_cart(cart)
    return jsonify(cart), 200


@app.route("/api/cart/<int:catalog_id>", methods=["DELETE"])
def api_cart_remove(catalog_id):
    cart = load_cart()
    cart = [c for c in cart if c["catalog_id"] != catalog_id]
    save_cart(cart)
    return "", 204


@app.route("/api/cart/clear", methods=["POST"])
def api_cart_clear():
    save_cart([])
    return "", 204


@app.route("/api/shipping", methods=["GET"])
def api_shipping():
    weight_kg = float(request.args.get("weight_kg", 0))
    city = request.args.get("city", "Москва")
    methods = lookup_shipping(weight_kg, city)
    return jsonify({"methods": methods, "weight_kg": round(weight_kg, 3), "city": city})


@app.route("/api/cities", methods=["GET"])
def api_cities():
    return jsonify(get_available_cities())


@app.route("/api/methods", methods=["GET"])
def api_methods():
    methods = set()
    for row in prices_data:
        for key in row:
            if key.endswith("_итого") and row[key]:
                methods.add(key[: -len("_итого")])
    return jsonify(sorted(methods))


@app.route("/api/exchange-rate", methods=["GET"])
def api_exchange_rate():
    now = time.time()
    if exchange_rate_cache["rate"] and now - exchange_rate_cache["fetched_at"] < 3600:
        return jsonify({"rate": exchange_rate_cache["rate"]})
    try:
        resp = requests.get("https://www.cbr-xml-daily.ru/daily_json.js", timeout=10)
        data = resp.json()
        rate = data["Valute"]["USD"]["Value"]
        exchange_rate_cache["rate"] = rate
        exchange_rate_cache["fetched_at"] = now
        return jsonify({"rate": rate})
    except Exception as e:
        return jsonify({"error": str(e)}), 502


scraper_state: dict = {"running": False, "log_lines": [], "done": False, "ok": None, "error": None}
scraper_lock = threading.Lock()


def run_scraper_background():
    with scraper_lock:
        scraper_state["running"] = True
        scraper_state["done"] = False
        scraper_state["ok"] = None
        scraper_state["error"] = None
        scraper_state["log_lines"] = []
    try:
        proc = subprocess.Popen(
            ["python", "-u", "scrape_prices.py"],
            cwd=str(BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for line in proc.stdout:
            line = line.rstrip("\n")
            with scraper_lock:
                scraper_state["log_lines"].append(line)
        proc.wait()
        load_prices()
        with scraper_lock:
            scraper_state["ok"] = proc.returncode == 0
            if proc.returncode != 0:
                scraper_state["error"] = f"Process exited with code {proc.returncode}"
    except Exception as e:
        with scraper_lock:
            scraper_state["ok"] = False
            scraper_state["error"] = str(e)
    finally:
        with scraper_lock:
            scraper_state["running"] = False
            scraper_state["done"] = True


@app.route("/api/refresh-prices", methods=["POST"])
def api_refresh_prices():
    with scraper_lock:
        if scraper_state["running"]:
            return jsonify({"ok": False, "error": "Scraper already running"}), 409
    t = threading.Thread(target=run_scraper_background, daemon=True)
    t.start()
    return jsonify({"ok": True, "message": "Scraper started"})


@app.route("/api/refresh-prices/stream")
def api_refresh_prices_stream():
    def generate():
        sent = 0
        while True:
            with scraper_lock:
                lines = scraper_state["log_lines"][sent:]
                done = scraper_state["done"]
                ok = scraper_state["ok"]
                error = scraper_state["error"]
                running = scraper_state["running"]
            for line in lines:
                yield f"data: {json.dumps({'type': 'log', 'message': line})}\n\n"
                sent += 1
            if done:
                yield f"data: {json.dumps({'type': 'done', 'ok': ok, 'error': error})}\n\n"
                break
            if not running and not done:
                yield f"data: {json.dumps({'type': 'done', 'ok': False, 'error': 'Scraper not running'})}\n\n"
                break
            time.sleep(0.5)
    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/prices", methods=["GET"])
def api_prices():
    mtime = None
    if PRICES_FILE.exists():
        ts = os.path.getmtime(PRICES_FILE)
        mtime = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    city_filter = request.args.get("city")
    rows = prices_data
    if city_filter:
        rows = [r for r in rows if r.get("city") == city_filter]
    return jsonify({"rows": rows, "updated_at": mtime})


load_prices()

if __name__ == "__main__":
    app.run(debug=True, port=5001)
