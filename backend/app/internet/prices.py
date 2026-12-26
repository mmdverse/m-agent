"""Fast live market prices from public JSON APIs — no Chromium, no search crawl."""
from __future__ import annotations
import json, time
from datetime import datetime, timezone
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


async def market_price(asset: str = "bitcoin", currency: str = "usd") -> dict:
    """Return a verified live price from CoinGecko, falling back to Binance."""
    key = (asset or "bitcoin").strip().lower()
    name, symbol, cg_id, pair = ASSETS.get(key, (asset.strip(), asset.strip().upper(), key, f"{key.upper()}USDT"))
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
    if cur in ("usd", "irr"):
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
