"""Cost of living for a job's city from Numbeo (https://www.numbeo.com).

Two ways to get the numbers, tried in this order:
  1. The official Numbeo API, when NUMBEO_API_KEY is set (paid).
  2. Reading the public city page, e.g. https://www.numbeo.com/cost-of-living/in/Lisbon
     (on by default; set NUMBEO_SCRAPE=false to turn it off). The page parsing follows
     rafaelgreca/numbeo-scraper (MIT licence, https://github.com/rafaelgreca/numbeo-scraper),
     rewritten without its pandas/numpy dependencies and extended to read Numbeo's
     "single person monthly costs" estimate.
     Numbeo's terms of use restrict automated access to its website; this mode is kept
     light (one page per city, cached for CACHE_DAYS, a pause between requests).

Results are cached per city in jobs.db. Callers fall back to the AI estimate from lib.llm
when this returns None.
"""
import json
import logging
import os
import re
import sqlite3
import time
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

SITE = "https://www.numbeo.com"
API_BASE = f"{SITE}/api"
RENT_1BR_CENTRE_ITEM = 26
RENT_1BR_OUTSIDE_ITEM = 27
AVG_NET_SALARY_ITEM = 105    # average monthly net salary (after tax)
CACHE_DAYS = 30
MISS_CACHE_DAYS = 7          # cities Numbeo has no data for are retried after a week
PAUSE_SECONDS = 3            # between page requests
DB_PATH = "jobs.db"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

RATE_LIMIT_PAUSE = 3600     # after Numbeo answers 429 (too many requests), leave it alone this long

_last_request = 0.0
_blocked_until = 0.0


def is_configured():
    return bool(os.getenv("NUMBEO_API_KEY")) or os.getenv("NUMBEO_SCRAPE", "true").lower() not in ("0", "false", "no", "off")


def get_living_costs(cities, country=""):
    """First city in `cities` (a name or a list, e.g. ["Lisbon", "Porto Salvo"]) Numbeo has data for:
    {city, currency, without_rent, rent, rent_outside, avg_net_salary, url, source: 'Numbeo'} or None."""
    if not is_configured():
        return None
    if isinstance(cities, str):
        cities = [cities]
    for city in dict.fromkeys(c.strip() for c in cities if c and c.strip()):
        costs = _cached(city, country)
        if costs:
            return costs
    return None


def _cached(city, country):
    query = f"{city}, {country}" if country else city
    hit = _cache_get(query)
    if hit is not None:
        return hit or None
    if time.time() < _blocked_until:
        return None
    try:
        costs = _fetch_api(query) if os.getenv("NUMBEO_API_KEY") else _fetch_page(city, country)
    except Exception as e:
        # Network or layout problem: not cached, so it is tried again on the next job.
        logger.warning(f"Numbeo lookup failed for {query!r}: {e}")
        return None
    _cache_put(query, costs or {})
    if not costs:
        logger.info(f"Numbeo has no cost-of-living data for {query!r}")
    return costs


# ── Official API ─────────────────────────────────────────────────────────────

def _fetch_api(query):
    key = os.environ["NUMBEO_API_KEY"]
    est = requests.get(f"{API_BASE}/city_cost_estimator", timeout=30, params={
        "api_key": key, "query": query, "household_members": 1, "children": 0, "include_rent": "false"}).json()
    prices = requests.get(f"{API_BASE}/city_prices", timeout=30, params={
        "api_key": key, "query": query}).json()
    if "error" in est or "error" in prices:
        raise ValueError(est.get("error") or prices.get("error"))
    items = {int(p.get("item_id", 0)): float(p["average_price"]) for p in prices.get("prices", [])}
    return {
        "city": prices.get("name") or query.split(",")[0],
        "currency": (est.get("currency") or prices.get("currency") or "").upper(),
        "without_rent": float(est["overall_estimate"]),
        "rent": items[RENT_1BR_CENTRE_ITEM],
        "rent_outside": items.get(RENT_1BR_OUTSIDE_ITEM, 0.0),
        "avg_net_salary": items.get(AVG_NET_SALARY_ITEM, 0.0),
        "url": f"{SITE}/cost-of-living/in/{_slug(query.split(',')[0])}",
        "source": "Numbeo",
    }


# ── Public city page ─────────────────────────────────────────────────────────

def _slug(text):
    return "-".join(w[:1].upper() + w[1:] for w in re.split(r"\s+", text.strip()))


def _fetch_page(city, country):
    """Try /in/<City>; if that page is another country's city of the same name, /in/<City>-<Country>."""
    slugs = [_slug(city)]
    if country:
        slugs.append(f"{_slug(city)}-{_slug(country)}")
    for slug in slugs:
        url = f"{SITE}/cost-of-living/in/{quote(slug)}"
        costs = _parse_page(_get(url), url)
        if costs and (not country or costs.pop("country", "").lower().endswith(country.lower())):
            return costs
    return None


def _get(url):
    global _last_request
    wait = PAUSE_SECONDS - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()
    response = requests.get(url, timeout=30, headers={"User-Agent": USER_AGENT})
    if response.status_code == 429:
        global _blocked_until
        _blocked_until = time.time() + RATE_LIMIT_PAUSE
        logger.warning(f"Numbeo rate limit hit; using AI estimates for the next {RATE_LIMIT_PAUSE // 60} minutes")
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    return response.text


def _number(text):
    match = re.search(r"\d[\d,]*(?:\.\d+)?", text or "")
    return float(match.group().replace(",", "")) if match else None


def _parse_page(html, url):
    """{city, country, currency, without_rent, rent, rent_outside, url, source} or None if the page has no data."""
    if not html or "single person are" not in html:
        return None
    soup = BeautifulSoup(html, "html.parser")

    # "The estimated monthly costs for a single person are £624.6 (€749.3), excluding rent."
    # The first amount may be in the visitor's currency; the bracketed one is the local currency.
    marker = soup.find(string=re.compile("single person are"))
    amount = marker.find_next("span", class_="emp_number") if marker else None
    if amount is None:
        return None
    local = amount.find("span", class_="in_other_currency")
    without_rent = _number(local.get_text() if local else amount.get_text())

    selected = soup.select_one("select#displayCurrency option[selected]")
    currency = selected["value"].upper() if selected else ""

    # Price table rows (same table rafaelgreca/numbeo-scraper reads), in the local currency.
    rents = {}
    for row in soup.select("table.data_wide_table tr"):
        cells = row.find_all("td")
        if len(cells) >= 2:
            name = cells[0].get_text(" ", strip=True)
            if name.startswith("1 Bedroom Apartment"):
                rents["outside" if "Outside" in name else "centre"] = _number(cells[1].get_text())
            elif name.startswith("Average Monthly Net Salary"):
                rents["avg_net_salary"] = _number(cells[1].get_text())

    # "Do you live in Lisbon, Portugal?"
    place = ""
    for span in soup.select("span.purple_light"):
        if span.parent and "Do you live in" in span.parent.get_text():
            place = span.get_text(strip=True)
            break
    city, _, country = place.partition(", ") if place else ("", "", "")

    if not (without_rent and rents.get("centre") and currency):
        return None
    return {
        "city": city or url.rsplit("/", 1)[-1].replace("-", " "),
        "country": place.rsplit(", ", 1)[-1] if place else country,
        "currency": currency,
        "without_rent": without_rent,
        "rent": rents["centre"],
        "rent_outside": rents.get("outside") or 0.0,
        "avg_net_salary": rents.get("avg_net_salary") or 0.0,
        "url": url,
        "source": "Numbeo",
    }


# ── Cache in jobs.db ─────────────────────────────────────────────────────────

def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS living_cost_cache "
                 "(query TEXT PRIMARY KEY, data TEXT, fetched_at REAL)")
    return conn


def _cache_get(query):
    with _db() as conn:
        row = conn.execute("SELECT data, fetched_at FROM living_cost_cache WHERE query = ?", (query,)).fetchone()
    if not row:
        return None
    data = json.loads(row[0])
    if data and "avg_net_salary" not in data:
        return None   # cached before the average salary was read: fetch again
    max_age = (CACHE_DAYS if data else MISS_CACHE_DAYS) * 86400
    return data if time.time() - row[1] < max_age else None


def _cache_put(query, data):
    with _db() as conn:
        conn.execute("INSERT OR REPLACE INTO living_cost_cache VALUES (?, ?, ?)",
                     (query, json.dumps(data), time.time()))
