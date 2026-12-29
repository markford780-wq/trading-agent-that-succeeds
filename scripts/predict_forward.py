"""Forward test: write today's direction calls down BEFORE the outcome exists, score them when due.

This is the only clean test left for the 1-day to 30-day horizons: every past day has been looked at.
Each run (once a day, after the 00:00 UTC close):
1. scores every earlier call whose outcome date has passed;
2. retrains on all history up to the last completed daily close and records one call per coin per
   horizon in journal/forecasts.csv. "Confident" marks the 10% of today's calls (6 of 60) the model is
   most sure about; that rule is fixed here and never tuned on outcomes.
3. prints the running scorecard. Judge it only after 100+ independent days per horizon:
   coins called on the same day move together, so 60 calls on one day are closer to 1 call than to 60.

Usage: python scripts/predict_forward.py [--score-only]
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from common import ROOT
from predict_accuracy import clustered, feature_cols, fit_predict, panel, pct
from predict_data import cfg, load, universe

LOG = ROOT / "journal" / "forecasts.csv"
COLS = ["made", "horizon", "coin", "close", "p_up", "call", "confident", "model", "due",
        "due_close", "move_pct", "vs_median_pct", "correct"]
# Calls recorded each day. 'relative' asks whether the coin will beat the median coin of the 60
# (the market's direction removed): the one variant that held up on both halves in
# research/prediction-iterations.md. The others are the plain up/down calls.
TESTS = {"1d": ("1d", "direction", "boosted trees"),
         "7d": ("7d", "direction", "boosted trees"),
         "30d": ("30d", "direction", "boosted trees"),
         "30d-rel": ("30d", "relative", "logistic")}


def days(test: str) -> int:
    return int(str(test).split("d")[0])


def read() -> pd.DataFrame:
    log = pd.read_csv(LOG) if LOG.exists() else pd.DataFrame(columns=COLS)
    for col in COLS:
        if col not in log:
            log[col] = np.nan
    return log


def score_due(log: pd.DataFrame, closes: dict) -> pd.DataFrame:
    for i in log.index[log["correct"].isna()]:
        c = closes.get(log.at[i, "coin"])
        due = pd.Timestamp(log.at[i, "due"], tz="UTC")
        if c is None or due not in c.index:
            continue
        move = np.log(c[due] / log.at[i, "close"])
        log.at[i, "due_close"], log.at[i, "move_pct"] = c[due], 100 * np.expm1(move)
        if log.at[i, "call"] in ("up", "down"):
            log.at[i, "correct"] = np.nan if move == 0 else float((move > 0) == (log.at[i, "call"] == "up"))
    # Relative calls: scored against the median coin of the same day's cohort, once all are known.
    rel = log[log["call"].isin(["beat", "lag"]) & log["correct"].isna()]
    for _, g in rel.groupby(["made", "horizon"]):
        if g["move_pct"].isna().any():
            continue
        lm = np.log1p(g["move_pct"] / 100)
        vs = lm - lm.median()
        log.loc[g.index, "vs_median_pct"] = 100 * np.expm1(vs)
        log.loc[g.index, "correct"] = np.where(vs == 0, np.nan, ((vs > 0) == (g["call"] == "beat")).astype(float))
    return log


def scorecard(log: pd.DataFrame):
    done = log[log["correct"].notna()]
    if not len(done):
        print("Scorecard: nothing has come due yet.")
        return
    print("Scorecard (calls whose outcome is known):")
    for hz, g in done.groupby("horizon"):
        s = g.set_index(pd.to_datetime(g["made"]))["correct"]
        acc, lo, hi = clustered(s, days(hz))
        up = (g["move_pct"] > 0).mean() if not hz.endswith("rel") else 0.5
        conf = g[g["confident"].astype(str) == "True"]
        line = (f"  {hz}: {pct(acc)} right ({pct(lo)} to {pct(hi)}) on {len(g)} calls over "
                f"{g['made'].nunique()} days; the best constant guess would have scored {pct(max(up, 1 - up))}")
        if len(conf):
            line += f"; confident calls {pct(conf['correct'].mean())} on {len(conf)}"
        print(line)


def main():
    c = cfg()
    syms = universe()
    closes = {}
    for s in syms + ["BTCUSDT"]:
        closes[s[:-4]] = load(s, "1d", refresh=True)["close"]
    log = score_due(read(), closes)
    if "--score-only" not in sys.argv:
        rows = []
        for test, (hz, target, model) in TESTS.items():
            h = c["horizons"][hz]
            p, latest = panel(hz, h, syms, target=target, keep_latest=True)
            made = latest.index.max()
            today = latest[latest.index == made]
            if ((log["made"] == str(made.date())) & (log["horizon"] == test)).any():
                continue
            train = p[p.index + pd.Timedelta(days=h["ahead"]) <= made].iloc[-c["validation"]["max_train_rows"]:]
            pr = fit_predict(train, today, feature_cols(p))[model]
            if target == "relative":            # rank within the day: half 'beat', half 'lag'
                pr = pr - np.median(pr) + 0.5
            conf = np.abs(pr - 0.5)
            top = conf >= np.quantile(conf, 0.9)
            for (_, row), pu, t in zip(today.iterrows(), pr, top):
                call = ("up" if pu > 0.5 else "down") if target == "direction" else ("beat" if pu > 0.5 else "lag")
                rows.append({"made": str(made.date()), "horizon": test, "coin": row["coin"],
                             "close": closes[row["coin"]][made], "p_up": round(float(pu), 4),
                             "call": call, "confident": bool(t), "model": model,
                             "due": str((made + pd.Timedelta(days=h["ahead"])).date())})
            print(f"{test}: {len(today)} calls made on the {made.date()} close, due {rows[-1]['due']}; "
                  f"{(pr > 0.5).mean():.0%} up. Confident: "
                  + ", ".join(f"{r['coin']} {r['call']}" for r in rows[-len(today):] if r["confident"]))
        log = pd.concat([log, pd.DataFrame(rows)], ignore_index=True) if rows else log
    LOG.parent.mkdir(exist_ok=True)
    log[COLS].to_csv(LOG, index=False)
    scorecard(log)


if __name__ == "__main__":
    main()
