# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=1.2,<2"]
# ///
"""keepa-reseller-mcp: read-only Keepa tools for AI agents (Grok, Claude, any MCP client).

Built for Amazon resellers who want their agent to answer from real price history
instead of guessing. Every tool is read-only: Keepa's API cannot buy, list or change
anything, and this server never returns your API key.

Set KEEPA_API_KEY in the environment that launches the server.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("keepa-reseller")

KEEPA_EPOCH = datetime(2011, 1, 1, tzinfo=timezone.utc)
DOMAINS = {"us": "1", "uk": "2", "de": "3", "fr": "4", "jp": "5", "ca": "6", "it": "8", "es": "9", "in": "10", "mx": "11"}
CODE_RE = re.compile(r"[A-Za-z0-9]{8,14}")
SECRET_RE = re.compile(r"(?i)(api[_-]?key|key|token|secret|password|authorization|bearer)\s*[:=]\s*[^&\s\"']+")


def redact(text: str, limit: int = 300) -> str:
    """Strip anything that looks like a credential from an error message."""
    return SECRET_RE.sub(r"\1=[REDACTED]", str(text or ""))[:limit]


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "User-Agent": "keepa-reseller-mcp/1.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = resp.read()
    return gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw


def keepa_get(endpoint: str, params: dict | None = None) -> dict:
    """GET a Keepa endpoint. Returns Keepa's JSON, or {"error": ...} with the key redacted."""
    key = os.environ.get("KEEPA_API_KEY", "").strip()
    if not key:
        return {"error": "KEEPA_API_KEY is not set", "tokensLeft": None}
    query = dict(params or {}, key=key)
    url = "https://api.keepa.com/" + endpoint.lstrip("/") + "?" + urllib.parse.urlencode(query)
    try:
        data = json.loads(_fetch(url).decode("utf-8"))
    except Exception as exc:  # never let the URL (which holds the key) escape
        return {"error": redact(exc), "tokensLeft": None}
    return data if isinstance(data, dict) else {"error": "unexpected Keepa response", "tokensLeft": None}


def keepa_date(minutes) -> str | None:
    if not isinstance(minutes, (int, float)) or minutes < 0:
        return None
    return (KEEPA_EPOCH + timedelta(minutes=float(minutes))).date().isoformat()


def usd(cents) -> float | None:
    return round(cents / 100.0, 2) if isinstance(cents, (int, float)) and cents >= 0 else None


def _at(seq, i):
    return seq[i] if isinstance(seq, list) and 0 <= i < len(seq) else None


def series_summary(series, as_price: bool) -> dict | None:
    """Keepa history arrays alternate [time, value, time, value, ...]; -1 means no data."""
    if not isinstance(series, list) or len(series) < 2:
        return None
    vals, last_t, last_v = [], None, None
    for i in range(0, len(series) - 1, 2):
        last_t, last_v = series[i], series[i + 1]
        if isinstance(last_v, (int, float)) and last_v >= 0:
            vals.append(last_v)
    if not vals:
        return None
    conv = usd if as_price else (lambda v: v)
    return {"points": len(vals), "min": conv(min(vals)), "max": conv(max(vals)),
            "last": conv(last_v) if isinstance(last_v, (int, float)) and last_v >= 0 else None,
            "last_at": keepa_date(last_t)}


def summarize(p: dict) -> dict:
    stats = p.get("stats") if isinstance(p.get("stats"), dict) else {}
    cur = stats.get("current") if isinstance(stats.get("current"), list) else []
    csv = p.get("csv") if isinstance(p.get("csv"), list) else []
    rank = _at(cur, 3)
    return {
        "asin": p.get("asin"),
        "title": p.get("title"),
        "brand": p.get("brand"),
        "upcs": p.get("upcList") or [],
        "parent_asin": p.get("parentAsin"),
        "sales_rank": rank if isinstance(rank, (int, float)) and rank >= 0 else None,
        "amazon_price_usd": usd(_at(cur, 0)),
        "new_price_usd": usd(_at(cur, 1)),
        "buy_box_usd": usd(stats.get("buyBoxPrice")),
        "sales_rank_drops_30": stats.get("salesRankDrops30"),
        "sales_rank_drops_90": stats.get("salesRankDrops90"),
        "new_price_history": series_summary(_at(csv, 1), as_price=True),
        "sales_rank_history": series_summary(_at(csv, 3), as_price=False),
    }


def _codes(text: str) -> list[str]:
    return [c.strip() for c in (text or "").split(",") if CODE_RE.fullmatch(c.strip())][:10]


@mcp.tool()
def keepa_lookup(codes: str, marketplace: str = "us") -> dict:
    """Price and sales-rank history for up to 10 ASINs or UPC/EAN barcodes (comma list).
    Returns current new price, buy box, rank, 30/90-day rank drops (a sales proxy) and
    the min/max/last of the price and rank history. About 1 Keepa token per product."""
    items = _codes(codes)
    if not items:
        return {"error": "give 1-10 ASINs or UPC/EAN codes, comma separated"}
    params = {"domain": DOMAINS.get(marketplace.lower(), "1"), "stats": "180", "history": "1", "buybox": "1"}
    barcodes = [c for c in items if c.isdigit()]
    asins = [c.upper() for c in items if not c.isdigit()]
    results, tokens = [], None
    for field, group in (("asin", asins), ("code", barcodes)):
        if not group:
            continue
        data = keepa_get("product", dict(params, **{field: ",".join(group)}))
        tokens = data.get("tokensLeft", tokens)
        if data.get("error") and not data.get("products"):
            return {"error": redact(data["error"]), "tokens_left": tokens}
        results += [summarize(p) for p in data.get("products") or [] if isinstance(p, dict)]
    found = {r["asin"] for r in results}
    return {"results": results, "not_found": [a for a in asins if a not in found], "tokens_left": tokens}


@mcp.tool()
def keepa_finder(title: str = "", brand: str = "", min_price: float = 0, max_price: float = 0,
                 max_rank: int = 0, min_drops_30: int = 0, limit: int = 50, marketplace: str = "us") -> dict:
    """Keepa Product Finder: ASINs matching title words, brand, new-price range, best
    sales rank and minimum 30-day rank drops. Costs about 10+ tokens per call and returns
    ASINs only; run keepa_lookup on the few that look best."""
    sel: dict = {"perPage": max(50, min(int(limit), 200)), "page": 0}
    if title.strip():
        sel["title"] = title.strip()
    if brand.strip():
        sel["brand"] = [brand.strip()]
    if min_price:
        sel["current_NEW_gte"] = int(round(min_price * 100))
    if max_price:
        sel["current_NEW_lte"] = int(round(max_price * 100))
    if max_rank:
        sel["current_SALES_lte"] = int(max_rank)
    if min_drops_30:
        sel["salesRankDrops30_gte"] = int(min_drops_30)
    if len(sel) == 2:
        return {"error": "add at least one filter (title, brand, price, rank or drops)"}
    data = keepa_get("query", {"domain": DOMAINS.get(marketplace.lower(), "1"), "selection": json.dumps(sel)})
    if data.get("error"):
        return {"error": redact(data["error"]), "tokens_left": data.get("tokensLeft")}
    asins = data.get("asinList") or []
    return {"total_matches": data.get("totalResults"), "asins": asins[: int(limit)], "tokens_left": data.get("tokensLeft")}


@mcp.tool()
def keepa_tokens() -> dict:
    """How many Keepa tokens are left and how fast they refill. Free to call."""
    data = keepa_get("token")
    if data.get("error"):
        return {"error": redact(data["error"])}
    return {"tokens_left": data.get("tokensLeft"), "refill_per_minute": data.get("refillRate"),
            "refill_in_ms": data.get("refillIn")}


@mcp.tool()
def profit_check(sell_price: float, buy_cost: float = 0, referral_pct: float = 15.0,
                 fulfillment_fee: float = 0, inbound_ship: float = 0, min_profit: float = 5.0,
                 min_roi_pct: float = 30.0) -> dict:
    """Plain profit math, no API call. Given a sell price and your fees, returns profit and
    ROI at buy_cost, plus the highest buy cost that still clears both min_profit and
    min_roi_pct. A blank buy_cost means "work out my max cost", not "it was free"."""
    if sell_price <= 0:
        return {"error": "sell_price must be above 0"}
    fees = round(sell_price * referral_pct / 100 + fulfillment_fee + inbound_ship, 2)
    payout = round(sell_price - fees, 2)
    # Highest cost c with payout - c >= min_profit and (payout - c) / c >= min_roi.
    roi = min_roi_pct / 100
    max_cost = round(max(0.0, min(payout - min_profit, payout / (1 + roi) if roi > -1 else payout)), 2)
    out = {"sell_price": sell_price, "fees": fees, "payout": payout,
           "max_buy_cost": max_cost, "rule": f"profit >= ${min_profit:g} and ROI >= {min_roi_pct:g}%"}
    if buy_cost > 0:
        profit = round(payout - buy_cost, 2)
        out.update(buy_cost=buy_cost, profit=profit, roi_pct=round(profit / buy_cost * 100, 1),
                   passes=profit >= min_profit and profit / buy_cost >= roi)
    return out


if __name__ == "__main__":
    mcp.run()
