#!/usr/bin/env python3
"""Write data/crypto.json: 10 coins + 4 crypto stocks, stamped at the US cash close.

Called from update.py so the existing "Kurse aktualisieren" Action can commit
the file after a merge. Stdlib only. Yahoo Finance unofficial chart API.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "crypto.json"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)
NY = ZoneInfo("America/New_York")
MEZ = ZoneInfo("Europe/Berlin")

# NYSE full-day holidays (same list as js/common.js).
NYSE_HOLIDAYS = {
    date.fromisoformat(s) for s in
    "2025-01-01 2025-01-20 2025-02-17 2025-04-18 2025-05-26 2025-06-19 "
    "2025-07-04 2025-09-01 2025-11-27 2025-12-25 "
    "2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 "
    "2026-07-03 2026-09-07 2026-11-26 2026-12-25 "
    "2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 "
    "2027-07-05 2027-09-06 2027-11-25 2027-12-24".split()
}
# Regular-hours close is 16:00 ET; these sessions close at 13:00 ET.
EARLY_CLOSE = {
    date.fromisoformat(s) for s in
    "2025-07-03 2025-11-28 2025-12-24 2026-11-27 2026-12-24 2027-11-26 2027-12-23".split()
}

COINS = [
    ("BTC", "BTC-USD", "Bitcoin"),
    ("ETH", "ETH-USD", "Ethereum"),
    ("SOL", "SOL-USD", "Solana"),
    ("XRP", "XRP-USD", "XRP"),
    ("BNB", "BNB-USD", "BNB"),
    ("DOGE", "DOGE-USD", "Dogecoin"),
    ("ADA", "ADA-USD", "Cardano"),
    ("AVAX", "AVAX-USD", "Avalanche"),
    ("LINK", "LINK-USD", "Chainlink"),
    ("TRX", "TRX-USD", "TRON"),
]
STOCKS = [
    ("COIN", "Coinbase"),
    ("MSTR", "MicroStrategy"),
    ("MARA", "Marathon Digital"),
    ("RIOT", "Riot Platforms"),
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_chart(ticker: str, interval: str, range_: str) -> dict:
    url = (
        CHART.format(ticker=quote(ticker, safe=""))
        + f"?interval={interval}&range={range_}&includePrePost=false"
    )
    data = http_get_json(url)
    err = (data.get("chart") or {}).get("error")
    result = (data.get("chart") or {}).get("result") or []
    if err or not result:
        raise RuntimeError(f"Yahoo chart error for {ticker} {interval}/{range_}: {err or 'empty'}")
    return result[0]


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in NYSE_HOLIDAYS


def previous_trading_day(d: date) -> date:
    cur = d - timedelta(days=1)
    while not is_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def last_us_session(now: datetime | None = None) -> date:
    z = (now or datetime.now(timezone.utc)).astimezone(NY)
    d = z.date()
    # Before 09:30 ET the previous session is still the stamp.
    if z.hour * 60 + z.minute < 9 * 60 + 30:
        d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def trading_lookback(asof: date, steps: int) -> date:
    d = asof
    for _ in range(steps):
        d = previous_trading_day(d)
    return d


def last_session_of_year(year: int) -> date:
    d = date(year, 12, 31)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def close_hour(d: date) -> int:
    """Hour (ET) of the bar whose close is the cash close: 15:00–16:00, or 12:00–13:00."""
    return 12 if d in EARLY_CLOSE else 15


def us_close_from_hourly(result: dict) -> dict[date, float]:
    """Map session date -> close of the US cash-close hour, from Yahoo 1h bars."""
    ts = list(result.get("timestamp") or [])
    closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    by_day: dict[date, list[tuple[int, float]]] = {}
    for t, c in zip(ts, closes):
        if c is None:
            continue
        dt = datetime.fromtimestamp(int(t), NY)
        by_day.setdefault(dt.date(), []).append((dt.hour, float(c)))
    out: dict[date, float] = {}
    for d, bars in by_day.items():
        bars.sort()
        target = close_hour(d)
        exact = [p for p in bars if p[0] == target]
        if exact:
            out[d] = exact[-1][1]
            continue
        before = [p for p in bars if p[0] <= target]
        out[d] = (before or bars)[-1][1]
    return out


def daily_closes(result: dict) -> dict[date, float]:
    ts = list(result.get("timestamp") or [])
    closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    out: dict[date, float] = {}
    for t, c in zip(ts, closes):
        if c is None:
            continue
        d = datetime.fromtimestamp(int(t), NY).date()
        out[d] = float(c)
    return out


def pct(now: float | None, then: float | None) -> float | None:
    if now is None or then is None or then == 0:
        return None
    return round((now / then - 1.0) * 100.0, 2)


def pick_on_or_before(series: dict[date, float], d: date, limit: int = 5) -> float | None:
    cur = d
    for _ in range(limit + 1):
        if cur in series:
            return series[cur]
        cur -= timedelta(days=1)
    return None


def format_stand(asof: date) -> dict:
    # Stamp the stand at the cash close on the as-of date.
    hour = 13 if asof in EARLY_CLOSE else 16
    close_at = datetime(asof.year, asof.month, asof.day, hour, 0, tzinfo=NY)
    utc = close_at.astimezone(timezone.utc)
    return {
        "unix": int(utc.timestamp()),
        "iso_utc": utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "et": close_at.strftime("%d.%m.%Y, %H:%M ET"),
        "mez": close_at.astimezone(MEZ).strftime("%d.%m.%Y, %H:%M MEZ"),
        "label": f"US-Schluss {close_at.strftime('%d.%m.%Y')}",
    }


def row_from_series(ticker: str, name: str, ident: str, series: dict[date, float], asof: date, kind: str) -> dict:
    price = pick_on_or_before(series, asof, limit=0) or series.get(asof)
    if price is None:
        # last available on or before asof, one day slack for missing bars
        price = pick_on_or_before(series, asof, limit=1)
    d1 = trading_lookback(asof, 1)
    w1 = trading_lookback(asof, 5)
    m1 = trading_lookback(asof, 21)
    ytd = last_session_of_year(asof.year - 1)
    return {
        "id": ident,
        "ticker": ticker,
        "name": name,
        "kind": kind,
        "price": None if price is None else round(price, 6 if price < 1 else 4 if price < 100 else 2),
        "currency": "USD",
        "d1": pct(price, pick_on_or_before(series, d1)),
        "w1": pct(price, pick_on_or_before(series, w1)),
        "m1": pct(price, pick_on_or_before(series, m1)),
        "ytd": pct(price, pick_on_or_before(series, ytd, limit=6)),
        "session_date": asof.isoformat(),
    }


def update_crypto() -> dict:
    asof = last_us_session()
    coins = []
    stocks = []
    gaps: list[str] = []
    for ident, ticker, name in COINS:
        try:
            time.sleep(0.12)
            hourly = fetch_chart(ticker, "1h", "1y")
            series = us_close_from_hourly(hourly)
            row = row_from_series(ticker, name, ident, series, asof, "coin")
            if row["price"] is None:
                gaps.append(f"{ident}: no US-close bar on {asof}")
            coins.append(row)
        except Exception as exc:  # noqa: BLE001
            log(f"coin {ident} failed: {exc}")
            gaps.append(f"{ident}: {exc}")
            coins.append({
                "id": ident, "ticker": ticker, "name": name, "kind": "coin",
                "price": None, "currency": "USD", "d1": None, "w1": None, "m1": None, "ytd": None,
                "session_date": asof.isoformat(),
            })
    for ticker, name in STOCKS:
        try:
            time.sleep(0.12)
            daily = fetch_chart(ticker, "1d", "1y")
            series = daily_closes(daily)
            row = row_from_series(ticker, name, ticker, series, asof, "stock")
            if row["price"] is None:
                gaps.append(f"{ticker}: no close on {asof}")
            stocks.append(row)
        except Exception as exc:  # noqa: BLE001
            log(f"stock {ticker} failed: {exc}")
            gaps.append(f"{ticker}: {exc}")
            stocks.append({
                "id": ticker, "ticker": ticker, "name": name, "kind": "stock",
                "price": None, "currency": "USD", "d1": None, "w1": None, "m1": None, "ytd": None,
                "session_date": asof.isoformat(),
            })
    payload = {
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asof_date": asof.isoformat(),
        "stand": format_stand(asof),
        "stand_note": "Kurse zum US-Börsenschluss (nicht der 24/7-Livepreis). Ca. 15 Min. verzögert.",
        "source": "Yahoo Finance (unofficial chart API); Stichtag ist der US-Börsenschluss",
        "periods": {
            "d1": "1 Tag (seit dem vorherigen US-Handelstag)",
            "w1": "1 Woche (5 US-Handelstage)",
            "m1": "1 Monat (21 US-Handelstage)",
            "ytd": "Jahr bisher (seit dem letzten US-Handelstag des Vorjahrs)",
        },
        "gaps": gaps,
        "coins": coins,
        "stocks": stocks,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    try:
        payload = update_crypto()
    except Exception as exc:  # noqa: BLE001
        print(f"crypto update failed: {exc!r}", file=sys.stderr)
        return 1
    n_ok = sum(1 for r in payload["coins"] + payload["stocks"] if r.get("price") is not None)
    print(
        f"wrote {OUT}  {n_ok}/{len(payload['coins']) + len(payload['stocks'])} "
        f"Kurse  Stichtag {payload['asof_date']}"
    )
    if payload["gaps"]:
        for g in payload["gaps"]:
            print(f"  gap: {g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
