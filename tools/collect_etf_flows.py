#!/usr/bin/env python3
"""Collect daily shares outstanding, NAV and estimated flows for the 11 SPDR sector ETFs.

Source (free, official): State Street NAV-history workbooks, one file per ticker
  https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-<ticker>.xlsx
  Columns: Date, NAV, Shares Outstanding, Total Net Assets (newest first).

Flow for day t:
  flow_usd     = (shares_t - shares_{t-1}) * NAV_t
  flow_pct_aum = 100 * flow_usd / AUM_t
A day on which shares and NAV both jump by about the same ratio (>= 1.8x or
<= 1/1.8) is treated as a share split and gets no flow value.

Market close is an optional extra column from Yahoo Finance (not required for
the flow). urllib is tried first with a browser User-Agent; on HTTP 429 the
script can fall back to headless Chrome if google-chrome is installed.

Stdlib only. Writes:
  data/flows/sector_etf_flows.csv   (append-only by date+ticker)
  data/flows/latest.json            (most recent official as-of date)
  data/flows/crypto_etf_flows.csv   (IBIT, ETHA from iShares holdings)
  data/flows/crypto_etf_latest.json


Default: if the CSV is empty, backfill the last 60 trading days so weekly and
4-week totals are available immediately; later runs only append new dates.

Examples:
  python3 tools/collect_etf_flows.py
  python3 tools/collect_etf_flows.py --days 20
  python3 tools/collect_etf_flows.py --full
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "flows"
CSV_PATH = OUT_DIR / "sector_etf_flows.csv"
JSON_PATH = OUT_DIR / "latest.json"
CRYPTO_CSV_PATH = OUT_DIR / "crypto_etf_flows.csv"
CRYPTO_JSON_PATH = OUT_DIR / "crypto_etf_latest.json"
CACHE_DIR = ROOT / "tools" / ".cache" / "ssga"

SSGA_URL = "https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-{ticker}.xlsx"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=6mo&includePrePost=false"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
DATE_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")
MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}
SPLIT_RATIO = 1.8
NY = ZoneInfo("America/New_York")

SECTORS = [
    ("XLK", "Technologie"),
    ("XLF", "Finanzen"),
    ("XLV", "Gesundheit"),
    ("XLY", "Zyklischer Konsum"),
    ("XLP", "Basiskonsum"),
    ("XLI", "Industrie"),
    ("XLE", "Energie"),
    ("XLB", "Grundstoffe"),
    ("XLU", "Versorger"),
    ("XLRE", "Immobilien"),
    ("XLC", "Kommunikation"),
]

CSV_FIELDS = [
    "date",
    "ticker",
    "name",
    "shares",
    "nav",
    "aum_usd",
    "close",
    "delta_shares",
    "flow_usd",
    "flow_pct_aum",
    "source",
    "note",
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def parse_ssga_date(text: str) -> Optional[date]:
    m = DATE_RE.match(str(text).strip())
    if not m:
        return None
    day, mon, year = m.groups()
    month = MONTHS.get(mon.title())
    if not month:
        return None
    return date(int(year), month, int(day))


def parse_number(text: str) -> Optional[float]:
    if text is None:
        return None
    s = str(text).strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def col_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    out: list[str] = []
    t_tag = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"
    for si in root.findall("m:si", NS):
        out.append("".join(t.text or "" for t in si.iter(t_tag)))
    return out


def cell_value(cell: ET.Element, shared: list[str]) -> str:
    typ = cell.get("t")
    v = cell.find("m:v", NS)
    inline = cell.find("m:is", NS)
    t_tag = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"
    if typ == "s" and v is not None and v.text is not None:
        return shared[int(v.text)]
    if typ == "inlineStr" and inline is not None:
        return "".join(t.text or "" for t in inline.iter(t_tag))
    if v is not None and v.text is not None:
        return v.text
    return ""


def parse_navhist(path: Path) -> list[dict]:
    """Return official daily rows, oldest first, skipping the disclaimer footer."""
    with zipfile.ZipFile(path) as zf:
        shared = load_shared_strings(zf)
        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/")]
            if not sheets:
                raise RuntimeError(f"no worksheet in {path}")
            sheet_name = sheets[0]
        root = ET.fromstring(zf.read(sheet_name))
        raw_rows: list[list[str]] = []
        for row in root.findall("m:sheetData/m:row", NS):
            cells: dict[int, str] = {}
            for cell in row.findall("m:c", NS):
                cells[col_index(cell.get("r", "A1"))] = cell_value(cell, shared)
            if cells:
                width = max(cells) + 1
                raw_rows.append([cells.get(i, "") for i in range(width)])

    header_idx = None
    cols = {}
    for i, row in enumerate(raw_rows):
        names = [str(c).strip().lower() for c in row]
        if names and names[0] == "date":
            def find(needle: str) -> Optional[int]:
                for j, name in enumerate(names):
                    if needle in name:
                        return j
                return None
            nav_i, so_i, aum_i = find("nav"), find("shares outstanding"), find("total net assets")
            if nav_i is None or so_i is None or aum_i is None:
                continue
            header_idx = i
            cols = {"date": 0, "nav": nav_i, "shares": so_i, "aum": aum_i}
            break
    if header_idx is None:
        raise RuntimeError(f"NAV-history header not found in {path}")

    rows: list[dict] = []
    seen: set[date] = set()
    for row in raw_rows[header_idx + 1:]:
        if len(row) <= max(cols.values()):
            continue
        d = parse_ssga_date(row[cols["date"]])
        if d is None or d in seen:
            continue
        nav = parse_number(row[cols["nav"]])
        shares = parse_number(row[cols["shares"]])
        aum = parse_number(row[cols["aum"]])
        if nav is None or shares is None or aum is None:
            continue
        seen.add(d)
        rows.append({"date": d, "nav": nav, "shares": shares, "aum": aum})
    rows.sort(key=lambda r: r["date"])
    return rows


def http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_ssga(ticker: str, force: bool = False) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dest = CACHE_DIR / f"navhist-us-en-{ticker.lower()}.xlsx"
    if dest.exists() and dest.stat().st_size > 1000 and not force:
        age = time.time() - dest.stat().st_mtime
        if age < 6 * 3600:
            return dest
    url = SSGA_URL.format(ticker=ticker.lower())
    data = http_get(url)
    if len(data) < 1000 or data[:2] != b"PK":
        raise RuntimeError(f"SSGA navhist for {ticker} did not look like an xlsx ({len(data)} bytes)")
    dest.write_bytes(data)
    return dest


def yahoo_closes(ticker: str) -> dict[date, float]:
    url = YAHOO_CHART.format(ticker=ticker)
    raw = http_get(url)
    payload = json.loads(raw.decode("utf-8"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        err = (payload.get("chart") or {}).get("error")
        raise RuntimeError(f"Yahoo chart empty for {ticker}: {err}")
    block = result[0]
    stamps = block.get("timestamp") or []
    closes = ((block.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    out: dict[date, float] = {}
    for ts, close in zip(stamps, closes):
        if close is None:
            continue
        day = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(NY).date()
        out[day] = float(close)
    return out


def chrome_yahoo_closes(ticker: str) -> dict[date, float]:
    """Fallback when urllib is rate-limited. Uses headless Chrome if present."""
    import shutil
    import subprocess
    import tempfile

    chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    if not chrome:
        raise RuntimeError("google-chrome not found for Yahoo fallback")
    url = YAHOO_CHART.format(ticker=ticker)
    with tempfile.TemporaryDirectory(prefix="mts-flow-chrome-") as tmp:
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--user-data-dir=" + tmp,
            "--dump-dom",
            url,
        ]
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=60)
        text = proc.stdout or ""
    # The chart endpoint returns JSON; headless may wrap it in HTML.
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"Chrome Yahoo dump for {ticker} had no JSON")
    payload = json.loads(text[start:end + 1])
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise RuntimeError(f"Chrome Yahoo chart empty for {ticker}")
    block = result[0]
    stamps = block.get("timestamp") or []
    closes = ((block.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    out: dict[date, float] = {}
    for ts, close in zip(stamps, closes):
        if close is None:
            continue
        day = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(NY).date()
        out[day] = float(close)
    return out


def fetch_closes(ticker: str) -> tuple[dict[date, float], str]:
    try:
        return yahoo_closes(ticker), "yahoo"
    except urllib.error.HTTPError as exc:
        if exc.code not in (429, 503):
            raise
        log(f"Yahoo urllib {exc.code} for {ticker}, trying headless Chrome")
        return chrome_yahoo_closes(ticker), "yahoo-chrome"
    except urllib.error.URLError as exc:
        log(f"Yahoo urllib failed for {ticker} ({exc}), trying headless Chrome")
        return chrome_yahoo_closes(ticker), "yahoo-chrome"


def looks_like_split(prev: dict, cur: dict) -> bool:
    if prev["shares"] <= 0 or prev["nav"] <= 0:
        return False
    share_ratio = cur["shares"] / prev["shares"]
    nav_ratio = cur["nav"] / prev["nav"]
    if share_ratio <= 0 or nav_ratio <= 0:
        return False
    # Creations move shares, not NAV, by a large factor. A split moves both
    # in opposite directions by about the same factor.
    if share_ratio >= SPLIT_RATIO and abs((share_ratio * nav_ratio) - 1) < 0.05:
        return True
    if share_ratio <= 1 / SPLIT_RATIO and abs((share_ratio * nav_ratio) - 1) < 0.05:
        return True
    return False


def with_flows(rows: list[dict]) -> list[dict]:
    out = []
    prev = None
    for row in rows:
        item = dict(row)
        item["delta_shares"] = None
        item["flow_usd"] = None
        item["flow_pct_aum"] = None
        item["note"] = ""
        if prev is not None:
            if looks_like_split(prev, row):
                item["note"] = "split"
            else:
                delta = row["shares"] - prev["shares"]
                flow = delta * row["nav"]
                item["delta_shares"] = delta
                item["flow_usd"] = flow
                if row["aum"]:
                    item["flow_pct_aum"] = 100.0 * flow / row["aum"]
        out.append(item)
        prev = row
    return out


def load_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        rows = []
        for raw in reader:
            raw["date"] = date.fromisoformat(raw["date"])
            for key in ("shares", "nav", "aum_usd", "close", "delta_shares", "flow_usd", "flow_pct_aum"):
                raw[key] = parse_number(raw.get(key) or "")
            rows.append(raw)
        return rows


def fmt(value: Optional[float], nd: int = 4) -> str:
    if value is None:
        return ""
    if abs(value) >= 1 and float(value).is_integer():
        return str(int(value))
    return f"{value:.{nd}f}".rstrip("0").rstrip(".")


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda r: (r["date"], r["ticker"]))
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in ordered:
            writer.writerow({
                "date": row["date"].isoformat() if isinstance(row["date"], date) else row["date"],
                "ticker": row["ticker"],
                "name": row["name"],
                "shares": fmt(row.get("shares"), 4),
                "nav": fmt(row.get("nav"), 6),
                "aum_usd": fmt(row.get("aum_usd"), 2),
                "close": fmt(row.get("close"), 4),
                "delta_shares": fmt(row.get("delta_shares"), 4),
                "flow_usd": fmt(row.get("flow_usd"), 2),
                "flow_pct_aum": fmt(row.get("flow_pct_aum"), 6),
                "source": row.get("source") or "",
                "note": row.get("note") or "",
            })


def json_num(value: Optional[float], nd: int) -> Optional[float]:
    """Round like the CSV so latest.json is stable across no-op reruns."""
    if value is None:
        return None
    return round(float(value), nd)


def write_latest_json(path: Path, rows: list[dict], gaps: list[str]) -> None:
    if not rows:
        payload = {"updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "rows": []}
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    latest_date = max(r["date"] for r in rows)
    latest = [r for r in rows if r["date"] == latest_date]
    payload = {
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asof_date": latest_date.isoformat(),
        "source": "SSGA navhist (shares, NAV, AUM); Yahoo Finance (optional close)",
        "flow_definition": "flow_usd = (shares_t - shares_{t-1}) * NAV_t; flow_pct_aum = 100 * flow_usd / AUM_t",
        "gaps": gaps,
        "rows": [
            {
                "date": r["date"].isoformat(),
                "ticker": r["ticker"],
                "name": r["name"],
                "shares": json_num(r.get("shares"), 4),
                "nav": json_num(r.get("nav"), 6),
                "aum_usd": json_num(r.get("aum_usd"), 2),
                "close": json_num(r.get("close"), 4),
                "delta_shares": json_num(r.get("delta_shares"), 4),
                "flow_usd": json_num(r.get("flow_usd"), 2),
                "flow_pct_aum": json_num(r.get("flow_pct_aum"), 6),
                "source": r.get("source"),
                "note": r.get("note") or "",
            }
            for r in sorted(latest, key=lambda x: x["ticker"])
        ],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def print_table(rows: list[dict], asof: date) -> None:
    latest = [r for r in rows if r["date"] == asof]
    latest.sort(key=lambda r: r["ticker"])
    print(f"ETF flows as of {asof.isoformat()} (official SSGA NAV date)")
    print(
        f"{'Ticker':<6} {'Name':<20} {'Shares':>14} {'NAV':>10} {'Close':>10} "
        f"{'Δ shares':>12} {'Flow USD':>14} {'Flow % AUM':>11}"
    )
    for r in latest:
        def n(v, kind="num"):
            if v is None:
                return "–"
            if kind == "pct":
                return f"{v:+.3f}%"
            if kind == "usd":
                sign = "+" if v > 0 else "−" if v < 0 else ""
                return f"{sign}{abs(v):,.0f}"
            if kind == "shares":
                return f"{v:,.0f}"
            return f"{v:,.2f}"
        print(
            f"{r['ticker']:<6} {r['name']:<20} {n(r.get('shares'), 'shares'):>14} "
            f"{n(r.get('nav')):>10} {n(r.get('close')):>10} "
            f"{n(r.get('delta_shares'), 'shares'):>12} {n(r.get('flow_usd'), 'usd'):>14} "
            f"{n(r.get('flow_pct_aum'), 'pct'):>11}"
        )


def collect(days: Optional[int], full: bool, force_download: bool) -> tuple[list[dict], list[str]]:
    existing = load_csv(CSV_PATH)
    existing_keys = {(r["date"], r["ticker"]) for r in existing}
    gathered: list[dict] = []
    closes_by_ticker: dict[str, dict[date, float]] = {}
    close_source = {}
    gaps: list[str] = []

    for ticker, name in SECTORS:
        log(f"SSGA navhist {ticker}…")
        path = download_ssga(ticker, force=force_download)
        hist = with_flows(parse_navhist(path))
        if not hist:
            gaps.append(f"{ticker}: no parseable SSGA rows")
            continue
        if full:
            keep = hist
        elif days is not None:
            keep = hist[-days:]
        elif existing:
            last_official = hist[-1]["date"]
            # Only append dates newer than the latest stored row. Missing older
            # history is intentional (the first run stores a limited window).
            have = {d for d, t in existing_keys if t == ticker}
            newest = max(have) if have else None
            keep = [row for row in hist if newest is None or row["date"] > newest]
            if not keep and last_official in have:
                # still refresh the already-stored latest official day (NAV revisions)
                keep = [hist[-1]]
        else:
            keep = hist[-60:]
        try:
            closes, src = fetch_closes(ticker)
            closes_by_ticker[ticker] = closes
            close_source[ticker] = src
        except Exception as exc:  # noqa: BLE001 — close is optional
            log(f"Yahoo close for {ticker} skipped: {exc}")
            gaps.append(f"{ticker}: no Yahoo close ({exc})")
            closes_by_ticker[ticker] = {}
            close_source[ticker] = ""

        yahoo_days = set(closes_by_ticker[ticker])
        official_days = {row["date"] for row in hist}
        missing_official = sorted(d for d in yahoo_days if d > max(official_days))
        if missing_official and ticker == SECTORS[0][0]:
            gaps.append(
                "SSGA navhist latest date is "
                + max(official_days).isoformat()
                + "; Yahoo already has closes on "
                + ", ".join(d.isoformat() for d in missing_official)
                + " (shares/NAV/flow not yet available for those sessions)"
            )

        src_close = close_source[ticker]
        for row in keep:
            close = closes_by_ticker[ticker].get(row["date"])
            source = "ssga-navhist"
            if close is not None:
                source = f"ssga-navhist+{src_close}-close"
            gathered.append({
                "date": row["date"],
                "ticker": ticker,
                "name": name,
                "shares": row["shares"],
                "nav": row["nav"],
                "aum_usd": row["aum"],
                "close": close,
                "delta_shares": row["delta_shares"],
                "flow_usd": row["flow_usd"],
                "flow_pct_aum": row["flow_pct_aum"],
                "source": source,
                "note": row["note"],
            })

    # merge: new/refresh rows replace existing keys
    by_key = {(r["date"], r["ticker"]): r for r in existing}
    for row in gathered:
        by_key[(row["date"], row["ticker"])] = row
    merged = list(by_key.values())
    return merged, gaps



CRYPTO_ETFS = [
    ("IBIT", "iShares Bitcoin Trust", "https://www.ishares.com/us/products/333011/ibit/latest-holdings.csv"),
    ("ETHA", "iShares Ethereum Trust", "https://www.ishares.com/us/products/337614/etha/latest-holdings.csv"),
]
HOLDINGS_DATE_RE = re.compile(
    r'Fund Holdings as of,"?([A-Za-z]{3} \d{1,2}, \d{4})"?',
    re.IGNORECASE,
)
SHARES_RE = re.compile(r'Shares Outstanding,"?([0-9,]+(?:\.[0-9]+)?)"?', re.IGNORECASE)
VALUE_RE = re.compile(r'"?([0-9,]+(?:\.[0-9]+)?)"?')


def parse_mdy(text: str) -> Optional[date]:
    try:
        return datetime.strptime(text.strip(), "%b %d, %Y").date()
    except ValueError:
        return None


def parse_ishares_holdings(raw: str) -> dict:
    """Parse the official iShares latest-holdings CSV header + rows."""
    asof = None
    shares = None
    m = HOLDINGS_DATE_RE.search(raw)
    if m:
        asof = parse_mdy(m.group(1))
    m = SHARES_RE.search(raw)
    if m:
        shares = parse_number(m.group(1))
    aum = 0.0
    aum_found = False
    # Body rows look like: "BTC","BITCOIN",...,"44,259,570,649.28",...
    in_body = False
    for line in raw.splitlines():
        if line.startswith("Ticker,"):
            in_body = True
            continue
        if not in_body or not line or line.startswith('"The content') or line.startswith("CAREFULLY"):
            if in_body and line.startswith('"The content'):
                break
            continue
        # Market Value is the 5th column (index 4)
        cols = []
        cur = ""
        in_q = False
        for ch in line:
            if ch == '"':
                in_q = not in_q
                continue
            if ch == "," and not in_q:
                cols.append(cur)
                cur = ""
            else:
                cur += ch
        cols.append(cur)
        if len(cols) >= 5:
            val = parse_number(cols[4])
            if val is not None:
                aum += val
                aum_found = True
    if asof is None or shares is None:
        raise RuntimeError("iShares holdings CSV missing date or shares outstanding")
    nav = (aum / shares) if (aum_found and shares) else None
    return {"date": asof, "shares": shares, "aum": aum if aum_found else None, "nav": nav}


def fetch_ishares(url: str) -> str:
    # asOf and a cache-buster: the bare URL can be served stale by a CDN.
    bust = f"{url}?asOf={date.today().strftime('%Y%m%d')}&_t={int(time.time())}"
    raw = http_get(bust).decode("utf-8", "replace")
    if "Shares Outstanding" not in raw:
        raw = http_get(url).decode("utf-8", "replace")
    if "Shares Outstanding" not in raw:
        raise RuntimeError("iShares holdings response had no shares outstanding")
    return raw


def collect_crypto_etfs() -> tuple[list[dict], list[str]]:
    existing = load_csv(CRYPTO_CSV_PATH)
    by_key = {(r["date"], r["ticker"]): r for r in existing}
    gaps: list[str] = []
    for ticker, name, url in CRYPTO_ETFS:
        try:
            log(f"iShares holdings {ticker}…")
            parsed = parse_ishares_holdings(fetch_ishares(url))
            close = None
            close_src = ""
            try:
                closes, src = fetch_closes(ticker)
                close = closes.get(parsed["date"])
                close_src = src
            except Exception as exc:  # noqa: BLE001
                gaps.append(f"{ticker}: no Yahoo close ({exc})")
            nav = parsed["nav"]
            if nav is None and close is not None:
                nav = close
            # previous official row for this ticker, for the flow
            prev = None
            earlier = [r for r in by_key.values() if r["ticker"] == ticker and r["date"] < parsed["date"]]
            if earlier:
                prev = max(earlier, key=lambda r: r["date"])
            delta = flow = flow_pct = None
            note = ""
            if prev is not None and prev.get("shares") and nav:
                if looks_like_split({"shares": prev["shares"], "nav": prev.get("nav") or nav}, {"shares": parsed["shares"], "nav": nav}):
                    note = "split"
                else:
                    delta = parsed["shares"] - prev["shares"]
                    flow = delta * nav
                    aum = parsed["aum"] or (parsed["shares"] * nav)
                    if aum:
                        flow_pct = 100.0 * flow / aum
            elif prev is None:
                note = "first snapshot, no flow yet"
            source = "ishares-holdings"
            if close is not None:
                source = f"ishares-holdings+{close_src}-close"
            by_key[(parsed["date"], ticker)] = {
                "date": parsed["date"],
                "ticker": ticker,
                "name": name,
                "shares": parsed["shares"],
                "nav": nav,
                "aum_usd": parsed["aum"],
                "close": close,
                "delta_shares": delta,
                "flow_usd": flow,
                "flow_pct_aum": flow_pct,
                "source": source,
                "note": note,
            }
        except Exception as exc:  # noqa: BLE001
            log(f"{ticker} holdings failed: {exc}")
            gaps.append(f"{ticker}: {exc}")
    return list(by_key.values()), gaps


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=None, help="Keep only the last N official trading days (default 60 on first run)")
    parser.add_argument("--full", action="store_true", help="Store the full SSGA history since inception")
    parser.add_argument("--force-download", action="store_true", help="Redownload SSGA workbooks even if cached")
    args = parser.parse_args(argv)

    rows, gaps = collect(days=args.days, full=args.full, force_download=args.force_download)
    if not rows:
        log("No rows collected.")
        return 1
    write_csv(CSV_PATH, rows)
    write_latest_json(JSON_PATH, rows, gaps)
    asof = max(r["date"] for r in rows)
    print_table(rows, asof)
    print(f"\nWrote {CSV_PATH.relative_to(ROOT)} ({len(rows)} rows) and {JSON_PATH.relative_to(ROOT)}")
    if gaps:
        print("Gaps:")
        for g in gaps:
            print(f"  - {g}")
    try:
        crypto_rows, crypto_gaps = collect_crypto_etfs()
        if crypto_rows:
            write_csv(CRYPTO_CSV_PATH, crypto_rows)
            write_latest_json(CRYPTO_JSON_PATH, crypto_rows, crypto_gaps)
            casof = max(r["date"] for r in crypto_rows)
            print("\nKrypto-ETF-Flüsse")
            print_table(crypto_rows, casof)
            print(f"Wrote {CRYPTO_CSV_PATH.relative_to(ROOT)} ({len(crypto_rows)} rows)")
        if crypto_gaps:
            print("Krypto-ETF gaps:")
            for g in crypto_gaps:
                print(f"  - {g}")
    except Exception as exc:  # noqa: BLE001
        log(f"Krypto-ETF collect failed: {exc}")
        print(f"Krypto-ETF-Sammler fehlgeschlagen: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
