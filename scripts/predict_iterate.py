"""Test, learn, repeat: run variants of the direction study and log every result.

Rules that keep the loop honest:
- Each experiment uses the walk-forward from predict_accuracy.py. The model and the confidence
  threshold are chosen on the first half of the out-of-sample record ("choose") and measured on the
  second half ("measure"). Both halves have now been looked at, so together they are DEVELOPMENT data.
- Every experiment is appended to research/prediction-iterations.csv, failures included, so the
  number of things tried is on the record (the more you try, the more one passes by luck).
- The real test is the LOCKBOX: minute data from days the study never saw. It is run once, on the
  experiment picked from development results: python scripts/predict_iterate.py --lockbox <name>

Usage:
  python scripts/predict_iterate.py                 # run every experiment below
  python scripts/predict_iterate.py r1 r3           # only some rounds
  python scripts/predict_iterate.py --lockbox r1-15m-fine
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from common import ROOT
from predict_accuracy import (FINE_TICK, feature_cols, fit_predict, panel, pct, score, sp,
                              walk_forward)
from predict_data import cfg, universe

LOG = ROOT / "research" / "prediction-iterations.csv"
LOCKBOX = ("2026-12-01", "2026-12-08")
QUANTILES = [0.5, 0.2, 0.1, 0.05, 0.02, 0.01]   # share of calls kept, most confident first

H = {"1m": {"bar": "1m", "ahead": 1}, "5m": {"bar": "1m", "ahead": 5}, "15m": {"bar": "1m", "ahead": 15},
     "60m": {"bar": "1m", "ahead": 60}, "1h": {"bar": "1h", "ahead": 1}, "4h": {"bar": "1h", "ahead": 4},
     "1d": {"bar": "1d", "ahead": 1}, "7d": {"bar": "1d", "ahead": 7}, "30d": {"bar": "1d", "ahead": 30}}

# name: (round, horizon, options, what it tests)
EXPERIMENTS = {
    "r0-1m": ("r0", "1m", {}, "Baseline repeated: 1 minute, all coins"),
    "r1-5m": ("r1", "5m", {}, "Longer intraday horizon: do moves outgrow the cost?"),
    "r1-15m": ("r1", "15m", {}, "Longer intraday horizon"),
    "r1-60m": ("r1", "60m", {}, "Longer intraday horizon"),
    "r1-4h": ("r1", "4h", {}, "Longer intraday horizon (hourly bars)"),
    "r1-5m-fine": ("r1", "5m", {"fine": True}, "Fine-step coins only: no bounce effect"),
    "r1-15m-fine": ("r1", "15m", {"fine": True}, "Fine-step coins only"),
    "r1-60m-fine": ("r1", "60m", {"fine": True}, "Fine-step coins only"),
    "r2-15m-rel": ("r2", "15m", {"target": "relative"}, "Beat the median coin (market direction removed)"),
    "r2-1d-rel": ("r2", "1d", {"target": "relative"}, "Beat the median coin"),
    "r2-7d-rel": ("r2", "7d", {"target": "relative"}, "Beat the median coin"),
    "r2-30d-rel": ("r2", "30d", {"target": "relative"}, "Beat the median coin"),
    "r4-30d-rel-ranked": ("r4", "30d", {"target": "relative", "ranked": True},
                          "Beat the median coin, calls ranked within each day (half 'beat', half 'lag')"),
    "r4-7d-rel-ranked": ("r4", "7d", {"target": "relative", "ranked": True}, "Same, 7 days"),
    "r3-1d-fund": ("r3", "1d", {"funding": True}, "Add perpetual funding rates"),
    "r3-7d-fund": ("r3", "7d", {"funding": True}, "Add perpetual funding rates"),
    "r3-30d-fund": ("r3", "30d", {"funding": True}, "Add perpetual funding rates"),
}


def tick_of(syms, bar="1m"):
    from predict_data import load
    out = {}
    for s in syms:
        c = load(s, bar)["close"]
        d = c.diff().abs()
        out[s] = (d[d > 0].quantile(0.01) / c).median()
    return out


def coins_for(opts: dict, syms: list[str]) -> list[str]:
    if not opts.get("fine"):
        return syms
    t = tick_of(syms)
    return [s for s in syms if t[s] < FINE_TICK]


def pick_threshold(choose: pd.DataFrame, model: str, ahead: int, cost: float) -> tuple[float, float]:
    """Most profitable share of confident calls on the 'choose' half (needs 200+ calls)."""
    conf = (choose[model] - 0.5).abs()
    best = (0.0, -np.inf, 1.0)
    for q in QUANTILES:
        thr = conf.quantile(1 - q)
        s = score(choose, model, ahead, cost, conf >= thr)
        if s["n"] >= 200:
            net = max(s["ls_net"], np.nan_to_num(s["long_net"], nan=-np.inf))
            if net > best[1]:
                best = (thr, net, q)
    return best[0], best[2]


def run(name: str, c: dict) -> dict:
    rnd, hz, opts, what = EXPERIMENTS[name]
    h = H[hz]
    cost = c["costs"]["round_trip_pct"] / 100 * (2 if opts.get("target") == "relative" else 1)
    syms = coins_for(opts, universe())
    print(f"\n=== {name}: {what} ({len(syms)} coins) ===", flush=True)
    p = panel(hz, h, syms, target=opts.get("target", "direction"), funding=opts.get("funding", False))
    r, _ = walk_forward(p, h["bar"], h["ahead"], c["validation"])
    if opts.get("ranked"):   # centre each moment's predictions: only the ranking between coins counts
        for m in ("logistic", "boosted trees"):
            r[m] = r[m] - r.groupby(level=0)[m].transform("median") + 0.5
    choose, measure = r[r["segment"] == "validation"], r[r["segment"] == "holdout"]
    model = max(["logistic", "boosted trees"], key=lambda m: score(choose, m, h["ahead"], cost)["acc"])
    allc = score(measure, model, h["ahead"], cost)
    thr, q = pick_threshold(choose, model, h["ahead"], cost)
    conf = score(measure, model, h["ahead"], cost, (measure[model] - 0.5).abs() >= thr)
    conf_c = score(choose, model, h["ahead"], cost, (choose[model] - 0.5).abs() >= thr)
    row = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), "experiment": name, "round": rnd,
           "horizon": hz, "what": what, "coins": len(syms), "model": model,
           "acc": allc["acc"], "acc_lo": allc["lo"], "best_constant": allc["best_constant"],
           "kept_share": q, "threshold": thr, "conf_choose_acc": conf_c["acc"], "conf_acc": conf["acc"],
           "conf_lo": conf["lo"], "conf_n": conf["n"], "conf_ls_net": conf["ls_net"],
           "conf_long_net": conf["long_net"], "median_move": allc["abs_move"], "cost": 100 * cost}
    print(f"  all calls {pct(allc['acc'])} (constant {pct(allc['best_constant'])}); "
          f"top {int(q * 100)}% by confidence: choose {pct(conf_c['acc'])}, measure {pct(conf['acc'])} "
          f"on {conf['n']:,} calls, {sp(conf['ls_net'])} long/short, {sp(conf['long_net'])} long-only "
          f"after costs", flush=True)
    return row


def lockbox(name: str, c: dict):
    """The one-time test on unseen days. Trains on all development data, applies the threshold
    chosen on development data, then scores days the study has never touched."""
    rnd, hz, opts, what = EXPERIMENTS[name]
    h = H[hz]
    if h["bar"] != "1m":
        sys.exit("Only minute-bar experiments have a lockbox; daily ones need a forward test.")
    done = pd.read_csv(LOG) if LOG.exists() else pd.DataFrame()
    if len(done) and ((done["experiment"] == name) & (done["round"] == "LOCKBOX")).any():
        sys.exit(f"{name} has already been run on the lockbox once. Running it again would make it development data.")
    dev_row = done[done["experiment"] == name].iloc[-1]
    cost = c["costs"]["round_trip_pct"] / 100 * (2 if opts.get("target") == "relative" else 1)
    syms = coins_for(opts, universe())
    target = opts.get("target", "direction")
    dev = panel(hz, h, syms, target=target)
    lb = panel(hz, h, syms, target=target, lockbox=LOCKBOX)
    gap = pd.Timedelta(minutes=h["ahead"])
    train = dev[dev.index + gap <= lb.index.min()].iloc[-c["validation"]["max_train_rows"]:]
    pr = fit_predict(train, lb, feature_cols(dev))
    model, thr = dev_row["model"], float(dev_row["threshold"])
    r = lb[["coin", "fwd", "y", "tick"]].copy()
    r[model] = pr[model]
    allc = score(r, model, h["ahead"], cost)
    conf = score(r, model, h["ahead"], cost, (r[model] - 0.5).abs() >= thr)
    print(f"\nLOCKBOX {name} ({LOCKBOX[0]} to {LOCKBOX[1]}, never seen before):")
    print(f"  all calls {pct(allc['acc'])} ({pct(allc['lo'])} to {pct(allc['hi'])}), constant {pct(allc['best_constant'])}")
    print(f"  confident calls (development threshold): {pct(conf['acc'])} ({pct(conf['lo'])} to {pct(conf['hi'])}) "
          f"on {conf['n']:,} calls; {sp(conf['ls_net'])} long/short, {sp(conf['long_net'])} long-only after costs")
    return {"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), "experiment": name,
            "round": "LOCKBOX", "horizon": hz, "what": f"Lockbox {LOCKBOX[0]} to {LOCKBOX[1]}: {what}",
            "coins": len(syms), "model": model, "acc": allc["acc"], "acc_lo": allc["lo"],
            "best_constant": allc["best_constant"], "kept_share": dev_row["kept_share"], "threshold": thr,
            "conf_choose_acc": np.nan, "conf_acc": conf["acc"], "conf_lo": conf["lo"], "conf_n": conf["n"],
            "conf_ls_net": conf["ls_net"], "conf_long_net": conf["long_net"],
            "median_move": allc["abs_move"], "cost": 100 * cost}


def append(rows: list[dict]):
    df = pd.DataFrame(rows)
    df.to_csv(LOG, mode="a", header=not LOG.exists(), index=False, float_format="%.5g")
    print(f"\nLogged {len(rows)} row(s) to {LOG.relative_to(ROOT)}")


def main():
    c = cfg()
    if "--lockbox" in sys.argv:
        append([lockbox(sys.argv[sys.argv.index("--lockbox") + 1], c)])
        return
    want = [a for a in sys.argv[1:] if not a.startswith("--")]
    names = [n for n, e in EXPERIMENTS.items() if not want or n in want or e[0] in want]
    rows = []
    for n in names:
        rows.append(run(n, c))
        append([rows[-1]])


if __name__ == "__main__":
    main()
