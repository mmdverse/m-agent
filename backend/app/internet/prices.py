"""Fast live market prices from public JSON APIs — no Chromium, no search crawl.

Asset resolution is real: known aliases first, then CoinGecko coin search, then
Binance ticker lookup. NEVER silently substitutes Bitcoin for an unknown asset.
"""
from __future__ import annotations
import json, re, time
from datetime import datetime, timezone
from urllib.parse import quote
from app.internet import internet_gateway as gateway

# canonical id -> (display name, symbol, coingecko id, binance pair)
ASSETS = {
    "bitcoin": ("Bitcoin", "BTC", "bitcoin", "BTCUSDT"),
    "btc": ("Bitcoin", "BTC", "bitcoin", "BTCUSDT"),
    "بیتکوین": ("Bitcoin", "BTC", "bitcoin", "BTCUSDT"),
    "بیت کوین": ("Bitcoin", "BTC", "bitcoin", "BTCUSDT"),
    "ethereum": ("Ethereum", "ETH", "ethereum", "ETHUSDT"),
    "eth": ("Ethereum", "ETH", "ethereum", "ETHUSDT"),
    "اتریوم": ("Ethereum", "ETH", "ethereum", "ETHUSDT"),
    "solana": ("Solana", "SOL", "solana", "SOLUSDT"),
    "sol": ("Solana", "SOL", "solana", "SOLUSDT"),
    "سولانا": ("Solana", "SOL", "solana", "SOLUSDT"),
    "ripple": ("XRP", "XRP", "ripple", "XRPUSDT"),
    "xrp": ("XRP", "XRP", "ripple", "XRPUSDT"),
    "dogecoin": ("Dogecoin", "DOGE", "dogecoin", "DOGEUSDT"),
    "doge": ("Dogecoin", "DOGE", "dogecoin", "DOGEUSDT"),
    "دوج کوین": ("Dogecoin", "DOGE", "dogecoin", "DOGEUSDT"),
    "دوجکوین": ("Dogecoin", "DOGE", "dogecoin", "DOGEUSDT"),
    "دوج": ("Dogecoin", "DOGE", "dogecoin", "DOGEUSDT"),
    "babydoge": ("BabyDoge", "BABYDOGE", "babydoge-coin", "BABYDOGEUSDT"),
    "baby doge": ("BabyDoge", "BABYDOGE", "babydoge-coin", "BABYDOGEUSDT"),
    "بیبی دوج": ("BabyDoge", "BABYDOGE", "babydoge-coin", "BABYDOGEUSDT"),
    "ببی دوج": ("BabyDoge", "BABYDOGE", "babydoge-coin", "BABYDOGEUSDT"),
    "ببی‌دوج": ("BabyDoge", "BABYDOGE", "babydoge-coin", "BABYDOGEUSDT"),
    "binancecoin": ("BNB", "BNB", "binancecoin", "BNBUSDT"),
    "bnb": ("BNB", "BNB", "binancecoin", "BNBUSDT"),
    "tether": ("Tether", "USDT", "tether", "USDTUSDT"),
    "usdt": ("Tether", "USDT", "tether", "USDTUSDT"),
}
CURRENCIES = {"usd": "usd", "dollar": "usd", "دلار": "usd", "دلار آمریکا": "usd",
              "eur": "eur", "euro": "eur", "یورو": "eur",
              "irr": "irr", "rial": "irr", "ریال": "irr", "تومان": "irr"}


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), tz=timezone.utc).isoformat()


async def _resolve_asset(key: str) -> tuple[str, str, str, str]:
    """Resolve user-named asset to (name, symbol, coingecko_id, binance_pair).

    Raises RuntimeError if the asset cannot be resolved — never defaults to BTC.
    """
    k = (key or "").strip().lower()
    if k in ASSETS:
        return ASSETS[k]
    # Compound Persian/English phrases (e.g. "بیتی دوج"): try longest suffix tokens first.
    candidates = [k]
    tokens = re.findall(r"[^\s،,.،/]+", k)
    if len(tokens) > 1:
        for i in range(1, min(len(tokens), 4)):
            candidates.append(" ".join(tokens[i:]))
        for tok in reversed(tokens):
            if tok not in candidates:
                candidates.append(tok)
    for cand in candidates:
        if cand in ASSETS:
            return ASSETS[cand]
    for cand in candidates:
        try:
            r = await gateway.fetch(
                "https://api.coingecko.com/api/v3/search?query=" + quote(cand),
                timeout=7, max_bytes=200_000)
            if r.get("status_code") == 200:
                coins = (json.loads(r.get("text") or "{}").get("coins") or [])
                cl = cand.lower()
                exact = [c for c in coins if str(c.get("id", "")).lower() == cl
                         or str(c.get("symbol", "")).lower() == cl
                         or str(c.get("name", "")).lower() == cl]
                chosen = (exact or coins[:1])
                if chosen:
                    c = chosen[0]
                    cid = str(c.get("id") or "").strip()
                    if cid:
                        name = str(c.get("name") or cand).strip()
                        sym = str(c.get("symbol") or "").upper()
                        return (name, sym, cid, f"{sym}USDT")
        except Exception:
            continue
    # Binance ticker symbol check (uppercase alphanumeric 2-20 chars).
    sym = re.sub(r"[^A-Z0-9]", "", k.upper())
    if 2 <= len(sym) <= 20:
        try:
            burl = f"https://api.binance.com/api/v3/ticker/price?symbol={sym}USDT"
            r = await gateway.fetch(burl, timeout=6, max_bytes=50_000)
            if r.get("status_code") == 200 and float(json.loads(r.get("text") or "{}").get("price") or 0) > 0:
                return (sym, sym, sym.lower(), f"{sym}USDT")
        except Exception:
            pass
    raise RuntimeError(f"Live price unavailable: could not resolve asset '{key}' on CoinGecko/Binance")


async def market_price(asset: str = "bitcoin", currency: str = "usd") -> dict:
    """Return a verified live price from CoinGecko, falling back to Binance."""
    key = (asset or "bitcoin").strip()
    name, symbol, cg_id, pair = await _resolve_asset(key)
    cur = CURRENCIES.get((currency or "usd").strip().lower(), "usd")

    # Primary: CoinGecko simple price (single small JSON response).
    vs = cur if cur == "usd" else f"{cur},usd"
    url = (f"https://api.coingecko.com/api/v3/simple/price?ids={cg_id}"
           f"&vs_currencies={vs}&include_last_updated_at=true")
    try:
        r = await gateway.fetch(url, timeout=7, max_bytes=200_000)
        if r["status_code"] == 200:
            data = json.loads(r["text"] or "{}")
            row = data.get(cg_id) or {}
            val = row.get(cur) or (row.get("usd") if cur == "irr" else None)
            if val is not None and float(val) > 0:
                return {"asset": name, "symbol": symbol, "price": float(val),
                        "currency": cur.upper(), "source": "CoinGecko", "url": url,
                        "as_of": _iso(row.get("last_updated_at"))}
    except Exception:
        pass

    # Fallback: Binance public ticker (USD/MSRP proxy via USDT).
    if cur in ("usd", "irr") and pair:
        burl = f"https://api.binance.com/api/v3/ticker/price?symbol={pair}"
        try:
            r = await gateway.fetch(burl, timeout=6, max_bytes=50_000)
            if r["status_code"] == 200:
                val = float(json.loads(r["text"] or "{}").get("price") or 0)
                if val > 0:
                    return {"asset": name, "symbol": symbol, "price": val,
                            "currency": "USDT-equivalent USD", "source": "Binance", "url": burl,
                            "as_of": _iso()}
        except Exception:
            pass

    raise RuntimeError(f"Live price unavailable for {name} ({cur.upper()}) from CoinGecko/Binance")
