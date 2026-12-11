"""Offline tests: Keepa is faked, so these run with no key and no network."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keepa_mcp as k  # noqa: E402

FAKE_KEY = "test-key-not-real-123"


@pytest.fixture
def keepa(monkeypatch):
    calls = []
    replies = {}

    def fake_fetch(url):
        calls.append(url)
        endpoint = url.split("api.keepa.com/")[1].split("?")[0]
        reply = replies.get(endpoint)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply or {}).encode()

    monkeypatch.setenv("KEEPA_API_KEY", FAKE_KEY)
    monkeypatch.setattr(k, "_fetch", fake_fetch)
    return calls, replies


PRODUCT = {
    "asin": "B0TEST0001", "title": "Test Cleat", "brand": "Acme", "upcList": ["012345678905"],
    "stats": {"current": [-1, 12999, -1, 4200], "buyBoxPrice": 13499, "salesRankDrops30": 9, "salesRankDrops90": 25},
    "csv": [None, [100, 15000, 200, 12000, 300, 12999], None, [100, 9000, 300, 4200]],
}


def test_lookup_summarizes_prices_and_rank(keepa):
    calls, replies = keepa
    replies["product"] = {"products": [PRODUCT], "tokensLeft": 55}
    out = k.keepa_lookup("B0TEST0001")
    r = out["results"][0]
    assert r["new_price_usd"] == 129.99 and r["buy_box_usd"] == 134.99
    assert r["sales_rank"] == 4200 and r["sales_rank_drops_30"] == 9
    assert r["new_price_history"]["min"] == 120.0 and r["new_price_history"]["max"] == 150.0
    assert out["tokens_left"] == 55 and out["not_found"] == []
    assert "asin=B0TEST0001" in calls[0]


def test_upcs_go_in_code_param_and_asins_in_asin(keepa):
    calls, replies = keepa
    replies["product"] = {"products": [], "tokensLeft": 50}
    out = k.keepa_lookup("012345678905, b0test0002")
    assert any("code=012345678905" in c for c in calls)
    assert any("asin=B0TEST0002" in c for c in calls)
    assert out["not_found"] == ["B0TEST0002", "012345678905"]


def test_upc_found_by_barcode_match(keepa):
    _, replies = keepa
    replies["product"] = {"products": [dict(PRODUCT, eanList=["0012345678905"])], "tokensLeft": 50}
    out = k.keepa_lookup("012345678905")
    assert out["not_found"] == [] and out["results"][0]["asin"] == "B0TEST0001"
    assert "barcodes" not in out["results"][0]


def test_bad_codes_rejected_without_calling_keepa(keepa):
    calls, _ = keepa
    assert "error" in k.keepa_lookup("not a code!, ;drop")
    assert calls == []


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("KEEPA_API_KEY", raising=False)
    assert k.keepa_tokens() == {"error": "KEEPA_API_KEY is not set"}


def test_key_never_leaks_in_errors(keepa):
    _, replies = keepa
    replies["token"] = RuntimeError(f"HTTP 500 for https://api.keepa.com/token?key={FAKE_KEY}")
    replies["product"] = RuntimeError(f"timeout api_key={FAKE_KEY}")
    for out in (k.keepa_tokens(), k.keepa_lookup("B0TEST0001")):
        assert FAKE_KEY not in json.dumps(out)
        assert "REDACTED" in json.dumps(out)


def test_key_never_leaks_even_unlabeled_or_structured(keepa):
    _, replies = keepa
    replies["token"] = RuntimeError(f"Rejected credential {FAKE_KEY}")
    replies["query"] = {"error": {"key": FAKE_KEY, "message": "bad"}, "tokensLeft": 1}
    for out in (k.keepa_tokens(), k.keepa_finder(brand="Acme")):
        assert FAKE_KEY not in json.dumps(out)


def test_finder_limit_is_clamped(keepa):
    _, replies = keepa
    replies["query"] = {"asinList": [f"B{i:03d}" for i in range(60)], "totalResults": 60, "tokensLeft": 9}
    assert len(k.keepa_finder(brand="Acme", limit=-1)["asins"]) == 1
    assert len(k.keepa_finder(brand="Acme", limit=999)["asins"]) == 60


def test_finder_builds_selection_in_cents(keepa):
    calls, replies = keepa
    replies["query"] = {"asinList": ["B01", "B02", "B03"], "totalResults": 3, "tokensLeft": 40}
    out = k.keepa_finder(brand="Acme", min_price=20.5, max_price=80, max_rank=50000, limit=2)
    sel = json.loads(__import__("urllib.parse").parse.parse_qs(calls[0].split("?")[1])["selection"][0])
    assert sel["current_NEW_gte"] == 2050 and sel["current_NEW_lte"] == 8000 and sel["brand"] == ["Acme"]
    assert out["asins"] == ["B01", "B02"] and out["total_matches"] == 3


def test_finder_needs_a_filter(keepa):
    calls, _ = keepa
    assert "error" in k.keepa_finder()
    assert calls == []


def test_profit_check_math():
    out = k.profit_check(sell_price=100, buy_cost=40, referral_pct=15, fulfillment_fee=5, min_profit=5, min_roi_pct=30)
    assert out["fees"] == 20 and out["payout"] == 80 and out["profit"] == 40 and out["roi_pct"] == 100.0
    assert out["passes"] is True
    # max cost: min(80 - 5, 80 / 1.3) = 61.54
    assert out["max_buy_cost"] == 61.53
    at_max = k.profit_check(sell_price=100, buy_cost=61.53, referral_pct=15, fulfillment_fee=5, min_profit=5, min_roi_pct=30)
    assert at_max["passes"] is True, "buying at exactly max_buy_cost must pass the rules"


def test_profit_check_impossible_rules():
    out = k.profit_check(sell_price=10, min_profit=20)
    assert out["max_buy_cost"] is None and "No buy cost" in out["note"]


def test_profit_check_blank_cost_is_not_free():
    out = k.profit_check(sell_price=30)
    assert "profit" not in out and "passes" not in out and out["max_buy_cost"] > 0


def test_only_read_only_tools_are_exposed():
    import asyncio
    names = {t.name for t in asyncio.run(k.mcp.list_tools())}
    assert names == {"keepa_lookup", "keepa_finder", "keepa_tokens", "profit_check"}


def test_profit_check_compares_unrounded_and_rejects_negatives():
    out = k.profit_check(sell_price=100, buy_cost=95.004, referral_pct=0, min_profit=5, min_roi_pct=0)
    assert out["passes"] is False, "$4.996 profit must not pass a $5 rule"
    assert "error" in k.profit_check(sell_price=100, min_roi_pct=-10)
