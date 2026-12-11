"""Can a model call the direction of a top-60 coin 62% of the time? An honest walk-forward test.

For each horizon (1 minute, 1 hour, 1 day, 7 days, 30 days) this script:
1. builds price, volatility, volume, order-flow (taker-buy share), BTC and calendar features,
   using only data known at the close of the bar where the call is made;
2. predicts up/down for every coin at every bar, retraining on the past before each block of time
   (walk-forward, with an embargo so no training label overlaps the test block);
3. picks the model and the confidence threshold on the validation period only, then scores them
   once on the hold-out (last 25% of time), which nothing was tuned on.

Honesty checks in the report:
- base rate: in a falling market "always down" scores well above 50%; a model has to beat the
  best constant guess for that period, chosen with hindsight;
- 95% intervals clustered by time: 60 coins on the same day mostly move together, so they are
  not 60 independent calls;
- trading result after costs: being right 62% of the time is worthless if the moves are smaller
  than the fee;
- many coins x horizons x models: some will cross 62% by luck, so the expected number of lucky
  coins is printed next to the real count.

Usage: python scripts/predict_accuracy.py [1m 1h 1d 7d 30d] [--no-write]
"""
from __future__ import annotations

import sys
import warnings
from datetime import date

import numpy as np
import pandas as pd
from scipy import stats as sst
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from common import ROOT
from predict_data import STEP_MS, cfg, load, universe

warnings.filterwarnings("ignore")

LOOKBACKS = {"1m": [1, 2, 3, 5, 10, 15, 30, 60, 240],
             "1h": [1, 2, 3, 6, 12, 24, 72, 168],
             "1d": [1, 2, 3, 7, 14, 30, 60, 90, 180]}
FINE_TICK = 0.0001        # price step under 0.01% of price
MODELS = ["always up", "majority", "momentum", "reversal", "logistic", "boosted trees"]


# ---------- features ----------

def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def features(df: pd.DataFrame, btc: pd.DataFrame, bar: str, ahead: int) -> pd.DataFrame:
    lr = np.log(df["close"])
    r1 = lr.diff()
    vol = r1.rolling(60 if bar != "1d" else 30, min_periods=20).std()
    f = pd.DataFrame(index=df.index)
    for k in LOOKBACKS[bar]:
        f[f"ret_{k}"] = (lr - lr.shift(k)) / (vol * np.sqrt(k))         # volatility-scaled return
    f["vol"] = vol
    f["vol_ratio"] = r1.rolling(10).std() / vol
    for n in (20, 50, 200):
        f[f"sma_{n}"] = lr - np.log(df["close"].rolling(n, min_periods=n).mean())
    f["rsi"] = rsi(df["close"])
    lv = np.log1p(df["volume"])
    f["volume_z"] = (lv - lv.rolling(60, min_periods=20).mean()) / lv.rolling(60, min_periods=20).std()
    share = (df["taker_buy_volume"] / df["volume"].replace(0, np.nan)) - 0.5   # order flow
    f["taker_buy"] = share
    f["taker_buy_5"] = share.rolling(5).mean()
    f["taker_buy_20"] = share.rolling(20).mean()
    f["range"] = (df["high"] - df["low"]) / df["close"] / vol
    f["trades_z"] = np.log1p(df["trades"]) - np.log1p(df["trades"]).rolling(60, min_periods=20).mean()
    b = np.log(btc["close"]).reindex(df.index)
    bvol = b.diff().rolling(60 if bar != "1d" else 30, min_periods=20).std()
    for k in (1, 5, max(ahead, 20)):
        f[f"btc_ret_{k}"] = (b - b.shift(k)) / (bvol * np.sqrt(k))
        f[f"vs_btc_{k}"] = (lr - lr.shift(k)) - (b - b.shift(k))
    f["btc_taker_buy"] = (btc["taker_buy_volume"] / btc["volume"]).reindex(df.index) - 0.5
    if bar == "1d":
        f["dow"] = df.index.dayofweek
    else:
        h = df.index.hour + df.index.minute / 60
        f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * h / 24), np.cos(2 * np.pi * h / 24)
    f["fwd"] = lr.shift(-ahead) - lr                                    # the thing being predicted
    f["mom"] = lr - lr.shift(ahead)
    f["mom_sign"] = np.sign(f["mom"])                                   # for the momentum baseline
    return f.replace([np.inf, -np.inf], np.nan)


NAN_OK = ("sma_200", "fund_")   # features allowed to be missing (short history, no perpetual)
SKIP = ("fwd", "mom", "mom_sign", "coin", "tick", "y")


def feature_cols(p: pd.DataFrame) -> list[str]:
    return [c for c in p.columns if c not in SKIP]


def funding_features(symbol: str, idx) -> pd.DataFrame:
    """Perpetual funding (what longs pay shorts), lagged a day so only published values are used."""
    from common import funding_history
    try:
        fu = funding_history(symbol)
    except Exception:
        return pd.DataFrame(index=idx)
    fu.index = pd.to_datetime(fu.index).tz_localize("UTC") + pd.Timedelta(days=1)
    fu = fu.reindex(idx)
    return pd.DataFrame({"fund_1d": fu, "fund_7d": fu.rolling(7, min_periods=3).mean(),
                         "fund_z": (fu.rolling(7, min_periods=3).mean() - fu.rolling(90, min_periods=30).mean())
                         / fu.rolling(90, min_periods=30).std()}, index=idx)


def panel(name: str, h: dict, syms: list[str], target: str = "direction", funding: bool = False,
          lockbox: tuple[str, str] | None = None, keep_latest: bool = False) -> pd.DataFrame:
    """One row per coin per bar. target 'direction': did it go up? 'relative': did it beat the
    median coin over the same window (market direction removed)? lockbox=(start, end) builds the
    rows for those unseen minute days instead, using earlier data only to warm up the features."""
    from predict_data import load_lockbox
    bar, ahead = h["bar"], h["ahead"]

    def get(s):
        df = load(s, bar)
        if lockbox:
            df = pd.concat([df.iloc[-2000:], load_lockbox(s, *lockbox)])
            df = df[~df.index.duplicated()].sort_index()
        return df

    btc = get("BTCUSDT")
    parts = []
    for s in syms:
        df = get(s)
        if len(df) < 500:
            continue
        f = features(df, btc, bar, ahead)
        if funding and bar == "1d":
            f = f.join(funding_features(s, f.index))
        f["coin"] = s[:-4]
        steps = df["close"].diff().abs()
        f["tick"] = steps[steps > 0].quantile(0.01) / df["close"]      # smallest price step, as a share
        if lockbox:
            f = f[f.index >= pd.Timestamp(lockbox[0], tz="UTC")]
        parts.append(f)
    p = pd.concat(parts)
    latest = p[p["fwd"].isna()] if keep_latest else None              # outcome not known yet
    p = p[p["fwd"].notna()]
    if target == "relative":
        p["fwd"] = p["fwd"] - p.groupby(level=0)["fwd"].transform("median")
        p["mom_sign"] = np.sign(p["mom"] - p.groupby(level=0)["mom"].transform("median"))
    p = p[p["fwd"] != 0]                                                # ties (no change) dropped
    feat = feature_cols(p)
    p = p.dropna(subset=[c for c in feat if not c.startswith(NAN_OK)])
    p[feat] = p[feat].astype("float32")
    p["y"] = (p["fwd"] > 0).astype("int8")
    if keep_latest:
        latest = latest.dropna(subset=[c for c in feat if not c.startswith(NAN_OK)])
        latest[feat] = latest[feat].astype("float32")
        return p.sort_index(), latest.sort_index()
    return p.sort_index()


# ---------- walk-forward ----------

def blocks(times: np.ndarray, v: dict) -> tuple[list, pd.Timestamp]:
    n = len(times)
    a, hstart = int(n * v["first_train_fraction"]), int(n * (1 - v["holdout_fraction"]))
    nv = v["folds"] // 2
    edges = list(np.linspace(a, hstart, nv + 1).astype(int)) + \
        list(np.linspace(hstart, n, v["folds"] - nv + 1).astype(int))[1:]
    edges[-1] = n
    return [(times[edges[i]], times[edges[i + 1]] if edges[i + 1] < n else None)
            for i in range(len(edges) - 1)], times[hstart]


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, feat: list[str]) -> dict[str, np.ndarray]:
    X, y, Xt = train[feat], train["y"].values, test[feat]
    out = {"always up": np.ones(len(test)),
           "majority": np.full(len(test), float(y.mean() > 0.5)),
           "momentum": (test["mom_sign"].values > 0).astype(float),
           "reversal": (test["mom_sign"].values < 0).astype(float)}
    lin_feat = [c for c in feat if not c.startswith(NAN_OK)]             # logistic can't take NaNs
    lt = train[lin_feat].notna().all(axis=1).values
    lo = make_pipeline(StandardScaler(), LogisticRegression(C=0.05, max_iter=300))
    lo.fit(train.loc[lt, lin_feat], y[lt])
    out["logistic"] = lo.predict_proba(Xt[lin_feat].fillna(0))[:, 1]
    gb = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                        min_samples_leaf=max(200, len(train) // 2000),
                                        l2_regularization=1.0, random_state=0)
    gb.fit(X, y)
    out["boosted trees"] = gb.predict_proba(Xt)[:, 1]
    return out


def walk_forward(p: pd.DataFrame, bar: str, ahead: int, v: dict):
    feat = feature_cols(p)
    times = np.array(sorted(p.index.unique()))
    blks, hstart = blocks(times, v)
    gap = pd.Timedelta(milliseconds=STEP_MS[bar] * ahead)
    res = []
    for i, (a, b) in enumerate(blks, 1):
        train = p[p.index + gap <= a]                                    # label fully known before a
        train = train.iloc[-v["max_train_rows"]:]
        test = p[(p.index >= a) & ((p.index < b) if b is not None else True)]
        if len(test) == 0 or train["y"].nunique() < 2:
            continue
        pr = fit_predict(train, test, feat)
        r = test[["coin", "fwd", "y", "tick"]].copy()
        for m in MODELS:
            r[m] = pr[m]
        res.append(r)
        print(f"    block {i}/{len(blks)}: trained on {len(train):,} rows, tested {len(test):,}", flush=True)
    out = pd.concat(res)
    out["segment"] = np.where(out.index >= hstart, "holdout", "validation")
    return out, hstart


# ---------- scoring ----------

def clustered(correct: pd.Series, ahead: int) -> tuple[float, float, float]:
    """Accuracy and 95% interval, treating all coins at one time as one cluster and
    overlapping horizons as one block (so the interval isn't faked narrow)."""
    g = correct.groupby(level=0).agg(["sum", "count"])
    blk = np.arange(len(g)) // max(ahead, 1)
    gb = g.groupby(blk).sum()
    acc = gb["sum"].sum() / gb["count"].sum()
    w = gb["count"] / gb["count"].mean()
    m = gb["sum"] / gb["count"]
    k = len(gb)
    se = np.sqrt(np.sum(w**2 * (m - acc) ** 2) / (k * (k - 1))) / np.mean(w) if k > 1 else np.nan
    return acc, acc - 1.96 * se, acc + 1.96 * se


def score(r: pd.DataFrame, model: str, ahead: int, cost: float, mask=None) -> dict:
    r = r if mask is None else r[mask]
    if len(r) == 0:
        return {"n": 0}
    pred_up = r[model] > 0.5
    correct = (pred_up == (r["y"] == 1)).astype(float)
    acc, lo, hi = clustered(correct, ahead)
    up = r["y"].mean()
    signed = np.where(pred_up, r["fwd"], -r["fwd"])                      # long if up, short if down
    # Each round trip pays the fee plus at least one price step (buy at the ask, sell at the bid).
    rt = cost + r["tick"].values
    longs = np.expm1(r.loc[pred_up, "fwd"].values) - rt[pred_up.values]
    return {"n": len(r), "acc": acc, "lo": lo, "hi": hi, "up_share": up,
            "best_constant": max(up, 1 - up),
            "ls_net": 100 * np.mean(np.expm1(signed) - rt),              # % per call, after costs
            "long_net": 100 * longs.mean() if len(longs) else np.nan,
            "up_calls": pred_up.mean(),
            "acc_up": (r.loc[pred_up, "y"] == 1).mean() if pred_up.any() else np.nan,
            "acc_down": (r.loc[~pred_up, "y"] == 0).mean() if (~pred_up).any() else np.nan,
            "all_mean": 100 * np.expm1(r["fwd"]).mean(),
            "abs_move": 100 * np.expm1(r["fwd"].abs()).median()}


def lucky_coins(r: pd.DataFrame, model: str, ahead: int, target: float) -> tuple[int, float, pd.Series]:
    """How many coins reached the target on their own, versus how many a coin-flip would."""
    pred_up = r[model] > 0.5
    c = (pred_up == (r["y"] == 1)).groupby(r["coin"]).agg(["mean", "count"])
    n_eff = (c["count"] / max(ahead, 1)).clip(lower=1).round().astype(int)
    expected = float(sum(sst.binom.sf(np.ceil(target * n) - 1, n, 0.5) for n in n_eff))
    return int((c["mean"] >= target).sum()), expected, c["mean"].sort_values(ascending=False)


def sp(x):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:+.3f}%"


def pct(x, d=1):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{100 * x:.{d}f}%"


def run_horizon(name: str, h: dict, syms: list[str], c: dict) -> tuple[list[str], dict]:
    bar, ahead, target, cost = h["bar"], h["ahead"], c["target_accuracy"], c["costs"]["round_trip_pct"] / 100
    print(f"\n=== {name}: {bar} bars, calling the direction {ahead} bar(s) ahead ===", flush=True)
    p = panel(name, h, syms)
    print(f"  {len(p):,} rows, {p['coin'].nunique()} coins, {p.index.min()} to {p.index.max()}", flush=True)
    r, hstart = walk_forward(p, bar, ahead, c["validation"])
    val, hold = r[r["segment"] == "validation"], r[r["segment"] == "holdout"]

    sv = {m: score(val, m, ahead, cost) for m in MODELS}
    sh = {m: score(hold, m, ahead, cost) for m in MODELS}
    chosen = max(["momentum", "reversal", "logistic", "boosted trees"], key=lambda m: sv[m]["acc"])

    # Selective calls: only act on the most confident 10% / 2%, threshold set on validation.
    sel = {}
    for q in (0.10, 0.02):
        conf_v = (val[chosen] - 0.5).abs()
        if conf_v.nunique() < 3:
            continue
        thr = conf_v.quantile(1 - q)
        mv, mh = conf_v >= thr, (hold[chosen] - 0.5).abs() >= thr
        sel[q] = (score(val, chosen, ahead, cost, mv), score(hold, chosen, ahead, cost, mh))

    n_lucky, exp_lucky, per_coin = lucky_coins(hold, chosen, ahead, target)
    fine_v, fine_h = val["tick"] < FINE_TICK, hold["tick"] < FINE_TICK
    fine = score(hold, chosen, ahead, cost, fine_h)
    fine_sel = None
    if 0.02 in sel and fine_h.any():
        thr = (val[chosen] - 0.5).abs().quantile(0.98)
        fine_sel = score(hold, chosen, ahead, cost, fine_h & ((hold[chosen] - 0.5).abs() >= thr))

    L = [f"### {name} ahead ({bar} bars)", "",
         f"Data: {p['coin'].nunique()} coins, {len(p):,} calls, {p.index.min():%Y-%m-%d %H:%M} to "
         f"{p.index.max():%Y-%m-%d %H:%M} UTC. Hold-out from {hstart:%Y-%m-%d %H:%M}. "
         f"Median size of the move being called: {sh[chosen]['abs_move']:.3f}% "
         f"(round-trip cost {100 * cost:.2f}%).", "",
         f"Hold-out: {pct(sh['always up']['up_share'])} of calls went up, so the best constant guess "
         f"(chosen with hindsight) already scores {pct(sh['always up']['best_constant'])}.", "",
         "| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' "
         "| Long/short % per call after costs | Spot long-only % per buy after costs |",
         "|---|---:|---:|---|---:|---:|---:|---:|---:|"]
    for m in MODELS:
        s, v = sh[m], sv[m]
        tag = " **(chosen on validation)**" if m == chosen else ""
        L.append(f"| {m}{tag} | {pct(v['acc'])} | {pct(s['acc'])} | {pct(s['lo'])} to {pct(s['hi'])} "
                 f"| {pct(s['up_calls'], 0)} | {pct(s['acc_up'])} | {pct(s['acc_down'])} "
                 f"| {sp(s['ls_net'])} | {sp(s['long_net'])} |")
    L.append("")
    if sel:
        L += ["Only the most confident calls of the chosen model (threshold fixed on validation):", "",
              "| Calls kept | Validation acc. | Hold-out acc. | Hold-out 95% range | Hold-out calls | Calls 'up' "
              "| Right when 'up' | Right when 'down' | Long/short % after costs | Spot long-only % after costs |",
              "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|"]
        for q, (a, b) in sel.items():
            if b["n"]:
                L.append(f"| top {int(q * 100)}% | {pct(a['acc'])} | {pct(b['acc'])} | {pct(b['lo'])} to "
                         f"{pct(b['hi'])} | {b['n']:,} | {pct(b['up_calls'], 0)} | {pct(b['acc_up'])} "
                         f"| {pct(b['acc_down'])} | {sp(b['ls_net'])} | {sp(b['long_net'])} |")
        L.append("")
    top = ", ".join(f"{k} {pct(x, 0)}" for k, x in per_coin.head(5).items())
    nf = hold.loc[fine_h, "coin"].nunique()
    if fine["n"]:
        L += [f"Fine-tick coins only ({nf} coins whose price step is under {100 * FINE_TICK:.2f}% of price, "
              f"so a one-step bounce can't pass for a forecast): hold-out {pct(fine['acc'])} "
              f"({pct(fine['lo'])} to {pct(fine['hi'])}), {sp(fine['ls_net'])} per call after costs"
              + (f"; most confident 2%: {pct(fine_sel['acc'])} on {fine_sel['n']:,} calls, "
                 f"{sp(fine_sel['ls_net'])} after costs" if fine_sel and fine_sel["n"] else "") + ".", ""]
    L += [f"Coins at or above {pct(target, 0)} on their own in the hold-out: **{n_lucky}** of "
          f"{len(per_coin)}; a coin-flip would put about **{exp_lucky:.1f}** there by luck. Best: {top}.", ""]

    s = sh[chosen]
    reached = s["acc"] >= target
    solid = reached and s["lo"] >= target and s["acc"] > s["best_constant"]
    best_sel = max((b for _, b in sel.values() if b["n"]), key=lambda b: b["acc"], default=None)
    sel_real = [(q, a, b) for q, (a, b) in sel.items()
                if b["n"] and a["acc"] >= target and b["lo"] >= target]
    profit = [b for _, _, b in sel_real if max(b["ls_net"], np.nan_to_num(b["long_net"], nan=-1)) > 0]
    sel_status = "no" if not sel_real else ("accuracy yes, profit after costs YES" if profit
                                            else "accuracy yes, but loses money after costs")
    sel_note = ("Confident-call subset reaches 62% on BOTH validation and hold-out: "
                + ", ".join(f"top {int(q * 100)}% ({pct(b['acc'])}, {b['n']:,} calls, "
                            f"{sp(b['ls_net'])} long/short and {sp(b['long_net'])} long-only per call after costs)"
                            for q, a, b in sel_real)
                + (". It makes money after costs." if profit else
                   ". It LOSES money after fees and spread: the moves it calls are smaller than the cost of trading them.")
                if sel_real else
                "No confident-call subset reached 62% on validation AND hold-out, so any high hold-out "
                "figure above is not evidence of skill (it was not there when the threshold was chosen).")
    verdict = ("PASSES: above 62% with the whole 95% range above it, and better than the best constant guess"
               if solid else
               "REACHED 62% but not convincingly (range dips below it, or a constant guess did as well)"
               if reached else f"FAILS: {pct(s['acc'])} on the hold-out")
    L += [f"**Verdict for {name}:** {verdict}. {sel_note}", ""]
    summary = {"horizon": name, "model": chosen, "acc": s["acc"], "lo": s["lo"], "hi": s["hi"],
               "best_constant": s["best_constant"], "ls_net": s["ls_net"],
               "sel_acc": best_sel["acc"] if best_sel else np.nan,
               "sel_n": best_sel["n"] if best_sel else 0,
               "sel_net": best_sel["ls_net"] if best_sel else np.nan,
               "sel_pass": sel_status, "lucky": n_lucky, "lucky_expected": exp_lucky, "verdict": verdict.split(":")[0]}
    print("\n".join(L), flush=True)
    return L, summary


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    c = cfg()
    hz = {k: v for k, v in c["horizons"].items() if not args or k in args}
    syms = universe()
    print(f"Universe ({len(syms)}): {' '.join(s[:-4] for s in syms)}")
    sections, summ = [], []
    for name, h in hz.items():
        L, s = run_horizon(name, h, syms, c)
        sections += L
        summ.append(s)

    head = [f"# Can we call crypto direction 62% of the time? ({date.today()})", "",
            "Research only. Produced by `python scripts/predict_accuracy.py`; settings in "
            "`config/prediction.yaml`. Nothing here places orders.", "",
            f"Universe: {len(syms)} coins (top Binance USDT pairs by 24h dollar volume with daily history "
            f"from {c['universe']['min_history_start']}; stablecoins, gold and wrapped coins excluded): "
            f"{' '.join(s[:-4] for s in syms)}.", "",
            "How to read this:",
            "- **Hold-out acc.** is the share of up/down calls that were right in the last 25% of time, "
            "which nothing was tuned on. 50% is a coin flip.",
            "- **Best constant guess** is what you'd score by always saying 'down' (or always 'up') "
            "in that period, chosen with hindsight. In a falling market this is well above 50%, so "
            "a model must beat it, not 50%.",
            "- **95% range** treats all coins at the same moment as one call, because they move together.",
            "- **Long/short after costs** assumes you can short; this repo trades spot only, so also check "
            "the long-only column in the detail. Costs are the fee plus one price step of spread.",
            "- A **confident-call subset** only counts if it was already at 62% on validation, when its "
            "threshold was set. A high hold-out figure that wasn't there before is luck or a market regime.",
            "",
            "## Summary (hold-out: the last 25% of time, never used for choosing)", "",
            "| Horizon | Model chosen on validation | Hold-out acc. | 95% range | Best constant guess | "
            "Long/short % per call after 0.2% costs | Best confident-call subset on hold-out: acc. (calls, % after costs) "
            "| Subset 62%+ on validation AND hold-out? | Verdict (all calls) |",
            "|---|---|---:|---|---:|---:|---|---|---|"]
    for s in summ:
        sel = (f"{pct(s['sel_acc'])} ({s['sel_n']:,}, {sp(s['sel_net'])})" if s["sel_n"] else "n/a")
        head.append(f"| {s['horizon']} | {s['model']} | {pct(s['acc'])} | {pct(s['lo'])} to {pct(s['hi'])} | "
                    f"{pct(s['best_constant'])} | {sp(s['ls_net'])} | {sel} | "
                    f"{s['sel_pass']} | {s['verdict']} |")
    head.append("")
    if "--no-write" not in sys.argv:
        out = ROOT / "research" / f"prediction-accuracy-{date.today()}.md"
        out.write_text("\n".join(head + ["## Detail by horizon", ""] + sections) + "\n")
        print(f"\nWrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
