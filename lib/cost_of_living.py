"""Cost of living for a job's city from the Numbeo API (paid; needs NUMBEO_API_KEY).

Numbeo's terms forbid scraping its website, so this only uses the official API:
  /api/city_cost_estimator  monthly costs for one person, without rent
  /api/city_prices          item 26 = 1-bedroom apartment in the city centre, rent per month
Results are cached per city in jobs.db for CACHE_DAYS to keep API usage low.
Without a key, callers keep the AI estimate from lib.llm.
"""
import json
import logging
import os
import sqlite3
import time

import requests

logger = logging.getLogger(__name__)

API_BASE = "https://www.numbeo.com/api"
RENT_1BR_CENTRE_ITEM = 26
CACHE_DAYS = 30
DB_PATH = "jobs.db"


def is_configured():
    return bool(os.getenv("NUMBEO_API_KEY"))


def get_living_costs(city, country):
    """{city, currency, without_rent, rent, source: 'Numbeo'} or None."""
    if not is_configured() or not city:
        return None
    query = f"{city}, {country}" if country else city
    cached = _cache_get(query)
    if cached is not None:
        return cached or None
    try:
        costs = _fetch(query)
    except Exception as e:
        logger.warning(f"Numbeo lookup failed for {query!r}: {e}")
        return None
    _cache_put(query, costs or {})
    return costs


def _fetch(query):
    key = os.environ["NUMBEO_API_KEY"]
    est = requests.get(f"{API_BASE}/city_cost_estimator", timeout=30, params={
        "api_key": key, "query": query, "household_members": 1, "children": 0, "include_rent": "false"}).json()
    prices = requests.get(f"{API_BASE}/city_prices", timeout=30, params={
        "api_key": key, "query": query}).json()
    if "error" in est or "error" in prices:
        raise ValueError(est.get("error") or prices.get("error"))
    without_rent = float(est["overall_estimate"])
    rent = next(float(p["average_price"]) for p in prices.get("prices", [])
                if int(p.get("item_id", 0)) == RENT_1BR_CENTRE_ITEM)
    return {
        "city": prices.get("name") or query.split(",")[0],
        "currency": (est.get("currency") or prices.get("currency") or "").upper(),
        "without_rent": without_rent,
        "rent": rent,
        "source": "Numbeo",
    }


def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS living_cost_cache "
                  "(query TEXT PRIMARY KEY, data TEXT, fetched_at REAL)")
    return conn


def _cache_get(query):
    with _db() as conn:
        row = conn.execute("SELECT data, fetched_at FROM living_cost_cache WHERE query = ?", (query,)).fetchone()
    if row and time.time() - row[1] < CACHE_DAYS * 86400:
        return json.loads(row[0])
    return None


def _cache_put(query, data):
    with _db() as conn:
        conn.execute("INSERT OR REPLACE INTO living_cost_cache VALUES (?, ?, ?)",
                     (query, json.dumps(data), time.time()))
