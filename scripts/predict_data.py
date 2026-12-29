"""Data for the direction-prediction study: universe selection and Binance candles with order flow.

Candles keep Binance's taker-buy volume (the share of volume where the buyer crossed the spread),
which is the simplest real order-flow signal available for free.

Usage: python scripts/predict_data.py        # build the universe and download everything
"""
from __future__ import annotations

import io
import time
import zipfile
from datetime import date, datetime, timezone

import pandas as pd
import requests

from common import CACHE, ROOT, load_yaml

API = "https://data-api.binance.vision/api/v3"
VISION = "https://data.binance.vision/data/spot/monthly/klines"
COLS = ["t", "open", "high", "low", "close", "volume", "close_t", "quote_volume",
        "trades", "taker_buy_volume", "taker_buy_quote", "ignore"]
STEP_MS = {"1m": 60_000, "1h": 3_600_000, "1d": 86_400_000}
PCACHE = CACHE / "predict"


def cfg() -> dict:
    return load_yaml("config/prediction.yaml")


def _get(url, params=None, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r
        except requests.RequestException:
            if i == tries - 1:
                raise
            time.sleep(2 ** i)


def _frame(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=COLS).drop(columns=["close_t", "ignore", "taker_buy_quote"])
    df["t"] = df["t"].astype("int64")
    df.loc[df["t"] > 10**14, "t"] //= 1000          # data.binance.vision uses microseconds from 2025
    for c in df.columns.drop("t"):
        df[c] = df[c].astype(float)
    df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
    df.index.name = "time"
    return df[~df.index.duplicated()].sort_index()


def api_klines(symbol: str, bar: str, start: str) -> pd.DataFrame:
    start_ms = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000)
    rows = []
    while True:
        r = _get(f"{API}/klines", {"symbol": symbol, "interval": bar, "startTime": start_ms, "limit": 1000})
        batch = r.json() if r is not None else []
        if not batch:
            break
        rows += batch
        start_ms = batch[-1][0] + STEP_MS[bar]
        if len(batch) < 1000:
            break
        time.sleep(0.05)
    return _frame(rows) if rows else pd.DataFrame()


def vision_month(symbol: str, bar: str, month: str) -> pd.DataFrame:
    r = _get(f"{VISION}/{symbol}/{bar}/{symbol}-{bar}-{month}.zip")
    if r is None:
        return pd.DataFrame()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        raw = pd.read_csv(z.open(z.namelist()[0]), header=None)
    if not str(raw.iloc[0, 0]).isdigit():          # some files carry a header row
        raw = raw.iloc[1:]
    return _frame(raw.values.tolist())


def last_full_months(n: int) -> list[str]:
    today = date.today().replace(day=1)
    out = []
    y, m = today.year, today.month
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y}-{m:02d}")
    return sorted(out)


def load(symbol: str, bar: str, refresh: bool = False) -> pd.DataFrame:
    """Cached candles. 1d: since 2017. 1h: since 2 years ago. 1m: last 2 full months."""
    path = PCACHE / f"{symbol}_{bar}.parquet"
    if path.exists() and not refresh:
        return pd.read_parquet(path)
    if bar == "1d":
        df = api_klines(symbol, "1d", "2017-01-01")
    elif bar == "1h":
        start = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=730)).strftime("%Y-%m-%d")
        df = api_klines(symbol, "1h", start)
    else:
        parts = [vision_month(symbol, "1m", m) for m in last_full_months(2)]
        parts = [p for p in parts if len(p)]
        df = pd.concat(parts) if parts else pd.DataFrame()
    if len(df):
        now = pd.Timestamp.now(tz="UTC")
        df = df[df.index + pd.Timedelta(milliseconds=STEP_MS[bar]) <= now]   # completed bars only
        PCACHE.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
    return df


def load_lockbox(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Minute bars from daily archive files, for days the study has never seen (the lockbox)."""
    path = PCACHE / f"{symbol}_1m_lockbox_{start}_{end}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    parts = []
    for d in pd.date_range(start, end, freq="D"):
        r = _get(f"https://data.binance.vision/data/spot/daily/klines/{symbol}/1m/{symbol}-1m-{d:%Y-%m-%d}.zip")
        if r is None:
            continue
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            raw = pd.read_csv(z.open(z.namelist()[0]), header=None)
        if not str(raw.iloc[0, 0]).isdigit():
            raw = raw.iloc[1:]
        parts.append(_frame(raw.values.tolist()))
    df = pd.concat(parts) if parts else pd.DataFrame()
    if len(df):
        PCACHE.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
    return df


def universe(refresh: bool = False) -> list[str]:
    """Top-N Binance USDT pairs by 24h dollar volume, with daily history from min_history_start.

    Note: chosen with today's volumes, so it is the list of coins that survived and stayed popular
    (survivorship bias). That matters less for direction calls than for returns, but it is not zero.
    """
    frozen = ROOT / "config" / "prediction_universe.csv"     # fixed list, so every run uses the same 60
    if frozen.exists() and not refresh:
        return pd.read_csv(frozen)["symbol"].tolist()
    path = PCACHE / "universe.csv"
    if path.exists() and not refresh:
        return pd.read_csv(path)["symbol"].tolist()
    c = cfg()["universe"]
    excl = set(c["exclude"])
    tick = _get(f"{API}/ticker/24hr").json()
    pairs = sorted((t for t in tick if t["symbol"].endswith("USDT")),
                   key=lambda t: -float(t["quoteVolume"]))
    start = pd.Timestamp(c["min_history_start"], tz="UTC")
    chosen = []
    for t in pairs:
        base = t["symbol"][:-4]
        if base in excl or base.endswith(("UP", "DOWN", "BULL", "BEAR")):
            continue
        d = load(t["symbol"], "1d", refresh=refresh)
        if len(d) == 0 or d.index[0] > start or d.index[-1] < pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=3):
            continue
        chosen.append((t["symbol"], float(t["quoteVolume"])))
        if len(chosen) == c["size"]:
            break
    PCACHE.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(chosen, columns=["symbol", "quote_volume_24h"]).to_csv(path, index=False)
    return [s for s, _ in chosen]


if __name__ == "__main__":
    # --new re-picks the 60 coins from today's volumes; otherwise the frozen list in config is used
    syms = universe(refresh="--new" in __import__("sys").argv)
    print(f"Universe ({len(syms)}): {' '.join(s[:-4] for s in syms)}")
    for bar in ("1h", "1m"):
        for i, s in enumerate(syms, 1):
            df = load(s, bar)
            print(f"{bar} {i:2d}/{len(syms)} {s}: {len(df)} bars", flush=True)
