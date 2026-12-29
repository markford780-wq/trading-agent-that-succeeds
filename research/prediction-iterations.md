# Test, learn, repeat: direction-prediction rounds (2026-12-09)

Every experiment is in [`prediction-iterations.csv`](prediction-iterations.csv), failures included
(17 development runs plus 1 lockbox run so far). Run them with `python scripts/predict_iterate.py`.

**How each round is judged.** Walk-forward out-of-sample predictions are split into two halves. The model
and the confidence cut-off (the share of calls kept, picked for the best profit after costs) are chosen on
the first half ("choose") and measured on the second ("measure"). Both halves have now been looked at
many times, so they are development data: with 17 tries, something was bound to look good by luck. Only
two things count as real tests:
1. **The lockbox**: minute data from 1 to 8 December 2026 that no experiment had touched. It can be used once.
2. **The forward test** (`scripts/predict_forward.py`): calls written to `journal/forecasts.csv` before
   the outcome exists, scored when they come due. Used for the 1-day to 30-day horizons, which have no
   untouched history left.

Costs: 0.20% per round trip plus one price step of spread; 0.40% for "beat the median" calls, which
need two trades (the coin and a hedge).

## Round 0: starting point
1-minute direction: 54.5% on all calls. The most confident 1% were right 87.7%, but lost 0.16% per
trade after costs. Moves (median 0.07%) are smaller than the cost.

## Round 1: longer intraday horizons, and coins without the "bounce"
| Test | All calls | Confident calls (choose → measure) | After costs |
|---|---:|---|---:|
| 5 minutes | 53.0% | 64.7% → 68.6% | −0.19% |
| 15 minutes | 52.7% | 67.1% → 63.0% | −0.25% |
| 60 minutes | 51.9% | 62.9% → 59.1% | −0.12% |
| 4 hours | 52.0% | 58.2% → 82.4% (449 calls) | +1.9% |
| 5 / 15 / 60 min, 11 fine-step coins | 52.1–52.6% | 52–56% → 49–60% | mostly negative |

**Learned:** moves get bigger with the horizon, but accuracy falls faster. The high 1–5 minute accuracy
comes mostly from coins with coarse price steps (price "bouncing" between bid and ask), which you can't
trade profitably. On fine-step coins there's almost nothing. The 4-hour 82% is the trap seen before: only
58% on the half it was chosen on, and 449 calls. **Rejected.**

## Round 2: "will this coin beat the median coin?" instead of "will it go up?"
| Test | All calls (fair baseline: 50%) | Confident calls (choose → measure) | After costs (long/short) |
|---|---:|---|---:|
| 15 minutes | 53.7% | 57.1% → 58.3% | −0.46% |
| 1 day | 52.1% | 66.8% → 59.4% | +0.25% |
| 7 days | 52.9% | 58.6% → 64.3% | +1.8% |
| 30 days | 54.1% | 64.6% → 74.7% (top 1%) | +15.1% |

**Learned:** most of "direction" is just the whole market moving. With that removed the baseline is a
fair 50%, and at 30 days accuracy rises steadily with confidence in **both** halves (logistic model,
measure half: all calls 54%, top 20% 67%, top 10% 70%, top 1% 75%). That's the first pattern that
holds up on both halves. It fits a known effect: coins that have been weak against the rest tend to stay
weak for weeks. **Kept as the candidate.**

## Round 3: add perpetual funding rates (1, 7 and 30 days)
All-call accuracy 51.4%, 52.9% and 59.0%, no better than without funding (51.9%, 54.3%, 59.0%).
**Rejected**, the same result as the funding filter in `research_filters.py`.

## Round 4: rank the "beat the median" calls within each day
The model's raw probabilities drifted: on 40% of days it said more than 80% of coins would beat the
median, which can't happen (on 8 December it said 92%). Fix: centre each day's predictions so half the
coins are "beat" and half "lag", and only the ranking between coins counts.

| Test | All calls (choose → measure) | Top 10% | Top 1% | After costs (top 1%, long/short) |
|---|---|---|---|---:|
| 30 days, ranked | 53.8% → 56.3% | 58.0% → 69.0% | 64.0% → 73.4% | +17.3% |
| 7 days, ranked | 54.1% (measure) | | 63.6% → 67.7% | +8.9% |

**Learned:** ranking improves all-call accuracy and removes the drift. At the very top the calls are
almost all "lag": the model is most sure about which coins will keep **under**-performing. **Adopted**
for the forward test.

## Lockbox (run once): 1-minute direction, December 1–8
All calls **54.0%** (53.6–54.5%). Confident calls (cut-off fixed on development data): **78.9%**
(77.7–80.2%) on 8,863 calls, **−0.195% per trade after costs**. The 62% accuracy target is genuinely met
on unseen data, but it doesn't make money: being right 79% of the time about moves smaller than the
spread is worthless.

## Where this leaves the 62% goal
| Horizon | Reaches 62%+? | Makes money after costs? | Status |
|---|---|---|---|
| 1 minute (confident calls) | **Yes**, confirmed on the lockbox | **No** | Closed |
| 5 min to 4 hours | Not reliably | No | Closed |
| 1 to 30 days, up/down | No: no better than always guessing the market's direction | | Closed |
| 30 days, beat the median (ranked, confident 10%) | 58% → 69% on development data | Yes on paper, but it needs shorting or a hedge | **Forward test running** |

Caveats on the candidate: the 30-day windows overlap, so the 69% rests on about 25 independent months;
the second half (Sep 2024 to Nov 2026) was a period when weak altcoins kept bleeding, which suits this
pattern; and the universe is today's top 60 (coins that died were never in it). The forward test will
settle it: judge it after at least 6 months of calls, not before.

**Using it in a spot-only account** (still to be tested before any rule change): the "lag" calls work as
a do-not-buy list, and the "beat" calls as a tie-breaker for which satellite coins to buy when the trend
rule fires. Neither needs shorting.
