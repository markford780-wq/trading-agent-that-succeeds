# Can we call crypto direction 62% of the time? (2026-12-09)

Research only. Produced by `python scripts/predict_accuracy.py`; settings in `config/prediction.yaml`. Nothing here places orders.

Universe: 60 coins (top Binance USDT pairs by 24h dollar volume with daily history from 2023-01-01; stablecoins, gold and wrapped coins excluded): BTC ETH SOL XRP ZEC NEAR BNB DOGE UNI TRX IOTX LINK LTC FET ADA ALGO AAVE AVAX HBAR BCH INJ XLM APE CKB WIN NMR QNT FIL DOT ICP FIDA MOVR DASH OP AUCTION APT JST AR CAKE ZEN STX CRV SHIB JOE BTTC WOO MBL IOTA RAY ETC XVG DODO ATOM LUNC GALA GTC LDO GLMR COMP CHZ.

How to read this:
- **Hold-out acc.** is the share of up/down calls that were right in the last 25% of time, which nothing was tuned on. 50% is a coin flip.
- **Best constant guess** is what you'd score by always saying 'down' (or always 'up') in that period, chosen with hindsight. In a falling market this is well above 50%, so a model must beat it, not 50%.
- **95% range** treats all coins at the same moment as one call, because they move together.
- **Long/short after costs** assumes you can short; this repo trades spot only, so also check the long-only column in the detail. Costs are the fee plus one price step of spread.
- A **confident-call subset** only counts if it was already at 62% on validation, when its threshold was set. A high hold-out figure that wasn't there before is luck or a market regime.

## Summary (hold-out: the last 25% of time, never used for choosing)

| Horizon | Model chosen on validation | Hold-out acc. | 95% range | Best constant guess | Long/short % per call after 0.2% costs | Best confident-call subset on hold-out: acc. (calls, % after costs) | Subset 62%+ on validation AND hold-out? | Verdict (all calls) |
|---|---|---:|---|---:|---:|---|---|---|
| 1m | boosted trees | 54.5% | 54.2% to 54.9% | 50.1% | -0.219% | 80.0% (18,958, -0.179%) | accuracy yes, but loses money after costs | FAILS |
| 1h | logistic | 52.3% | 51.7% to 53.0% | 50.9% | -0.250% | 57.4% (5,087, -0.092%) | no | FAILS |
| 1d | reversal | 50.2% | 48.4% to 52.0% | 52.4% | -0.328% | n/a | no | FAILS |
| 7d | boosted trees | 54.3% | 51.9% to 56.8% | 56.9% | +1.483% | 62.4% (2,812, +4.837%) | no | FAILS |
| 30d | logistic | 59.0% | 53.7% to 64.3% | 59.6% | +9.255% | 75.8% (591, +22.535%) | no | FAILS |

## Detail by horizon

### 1m ahead (1m bars)

Data: 60 coins, 2,629,639 calls, 2026-10-01 04:00 to 2026-11-30 23:58 UTC. Hold-out from 2026-11-15 18:59. Median size of the move being called: 0.074% (round-trip cost 0.20%).

Hold-out: 49.9% of calls went up, so the best constant guess (chosen with hindsight) already scores 50.1%.

| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % per call after costs | Spot long-only % per buy after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| always up | 49.5% | 49.9% | 49.4% to 50.4% | 100% | 49.9% | n/a | -0.245% | -0.245% |
| majority | 50.5% | 50.1% | 49.6% to 50.6% | 0% | n/a | 50.1% | -0.245% | n/a |
| momentum | 48.5% | 48.7% | 48.3% to 49.0% | 43% | 48.3% | 48.9% | -0.252% | -0.239% |
| reversal | 51.7% | 51.6% | 51.3% to 52.0% | 44% | 51.7% | 51.6% | -0.228% | -0.221% |
| logistic | 52.9% | 53.8% | 53.5% to 54.1% | 44% | 54.2% | 53.5% | -0.223% | -0.223% |
| boosted trees **(chosen on validation)** | 53.5% | 54.5% | 54.2% to 54.9% | 44% | 55.0% | 54.2% | -0.219% | -0.218% |

Only the most confident calls of the chosen model (threshold fixed on validation):

| Calls kept | Validation acc. | Hold-out acc. | Hold-out 95% range | Hold-out calls | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % after costs | Spot long-only % after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| top 10% | 63.6% | 66.1% | 65.5% to 66.8% | 75,192 | 42% | 68.0% | 64.8% | -0.202% | -0.198% |
| top 2% | 78.0% | 80.0% | 79.2% to 80.8% | 18,958 | 49% | 80.9% | 79.1% | -0.179% | -0.174% |

Fine-tick coins only (10 coins whose price step is under 0.01% of price, so a one-step bounce can't pass for a forecast): hold-out 52.2% (51.9% to 52.6%), -0.201% per call after costs; most confident 2%: 60.6% on 1,389 calls, -0.194% after costs.

Coins at or above 62% on their own in the hold-out: **13** of 60; a coin-flip would put about **0.1** there by luck. Best: BTTC 98%, MBL 81%, JOE 78%, SHIB 75%, IOTA 72%.

**Verdict for 1m:** FAILS: 54.5% on the hold-out. Confident-call subset reaches 62% on BOTH validation and hold-out: top 10% (66.1%, 75,192 calls, -0.202% long/short and -0.198% long-only per call after costs), top 2% (80.0%, 18,958 calls, -0.179% long/short and -0.174% long-only per call after costs). It LOSES money after fees and spread: the moves it calls are smaller than the cost of trading them.

### 1h ahead (1h bars)

Data: 60 coins, 988,001 calls, 2024-12-16 00:00 to 2026-12-09 20:00 UTC. Hold-out from 2026-06-11 21:00. Median size of the move being called: 0.423% (round-trip cost 0.20%).

Hold-out: 49.1% of calls went up, so the best constant guess (chosen with hindsight) already scores 50.9%.

| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % per call after costs | Spot long-only % per buy after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| always up | 48.9% | 49.1% | 48.2% to 50.0% | 100% | 49.1% | n/a | -0.271% | -0.271% |
| majority | 51.1% | 50.9% | 50.0% to 51.8% | 0% | n/a | 50.9% | -0.261% | n/a |
| momentum | 48.0% | 48.0% | 47.4% to 48.6% | 47% | 46.8% | 49.0% | -0.283% | -0.277% |
| reversal | 52.1% | 52.3% | 51.7% to 52.9% | 49% | 51.4% | 53.1% | -0.244% | -0.242% |
| logistic **(chosen on validation)** | 52.1% | 52.3% | 51.7% to 53.0% | 37% | 51.9% | 52.6% | -0.250% | -0.257% |
| boosted trees | 51.9% | 52.2% | 51.6% to 52.9% | 42% | 51.6% | 52.7% | -0.246% | -0.251% |

Only the most confident calls of the chosen model (threshold fixed on validation):

| Calls kept | Validation acc. | Hold-out acc. | Hold-out 95% range | Hold-out calls | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % after costs | Spot long-only % after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| top 10% | 55.3% | 55.2% | 53.4% to 57.1% | 21,637 | 33% | 57.0% | 54.4% | -0.202% | -0.169% |
| top 2% | 55.3% | 57.4% | 54.2% to 60.7% | 5,087 | 40% | 60.5% | 55.4% | -0.092% | -0.052% |

Fine-tick coins only (10 coins whose price step is under 0.01% of price, so a one-step bounce can't pass for a forecast): hold-out 51.4% (50.5% to 52.2%), -0.219% per call after costs; most confident 2%: 50.4% on 389 calls, -0.373% after costs.

Coins at or above 62% on their own in the hold-out: **1** of 60; a coin-flip would put about **0.0** there by luck. Best: BTTC 74%, GLMR 55%, MBL 54%, GTC 54%, FIDA 53%.

**Verdict for 1h:** FAILS: 52.3% on the hold-out. No confident-call subset reached 62% on validation AND hold-out, so any high hold-out figure above is not evidence of skill (it was not there when the threshold was chosen).

### 1d ahead (1d bars)

Data: 60 coins, 130,775 calls, 2018-02-13 00:00 to 2026-12-07 00:00 UTC. Hold-out from 2024-09-24 00:00. Median size of the move being called: 2.449% (round-trip cost 0.20%).

Hold-out: 47.6% of calls went up, so the best constant guess (chosen with hindsight) already scores 52.4%.

| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % per call after costs | Spot long-only % per buy after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| always up | 49.6% | 47.6% | 45.2% to 50.0% | 100% | 47.6% | n/a | -0.353% | -0.353% |
| majority | 49.2% | 52.4% | 50.0% to 54.8% | 0% | n/a | 52.4% | -0.023% | n/a |
| momentum | 47.0% | 49.9% | 48.1% to 51.7% | 47% | 47.4% | 52.2% | -0.040% | -0.184% |
| reversal **(chosen on validation)** | 53.0% | 50.2% | 48.4% to 52.0% | 52% | 47.9% | 52.7% | -0.328% | -0.486% |
| logistic | 52.4% | 51.4% | 49.6% to 53.3% | 49% | 49.0% | 53.7% | -0.132% | -0.324% |
| boosted trees | 52.3% | 51.9% | 49.8% to 54.1% | 41% | 49.5% | 53.7% | -0.051% | -0.245% |

Fine-tick coins only (13 coins whose price step is under 0.01% of price, so a one-step bounce can't pass for a forecast): hold-out 49.7% (47.6% to 51.7%), -0.305% per call after costs.

Coins at or above 62% on their own in the hold-out: **0** of 60; a coin-flip would put about **0.0** there by luck. Best: BTTC 55%, CHZ 53%, QNT 53%, NMR 52%, ETC 52%.

**Verdict for 1d:** FAILS: 50.2% on the hold-out. No confident-call subset reached 62% on validation AND hold-out, so any high hold-out figure above is not evidence of skill (it was not there when the threshold was chosen).

### 7d ahead (1d bars)

Data: 60 coins, 131,109 calls, 2018-02-13 00:00 to 2026-12-01 00:00 UTC. Hold-out from 2024-09-19 00:00. Median size of the move being called: 6.970% (round-trip cost 0.20%).

Hold-out: 43.1% of calls went up, so the best constant guess (chosen with hindsight) already scores 56.9%.

| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % per call after costs | Spot long-only % per buy after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| always up | 47.5% | 43.1% | 37.9% to 48.3% | 100% | 43.1% | n/a | -0.546% | -0.546% |
| majority | 47.9% | 56.9% | 51.7% to 62.1% | 0% | n/a | 56.9% | +1.608% | n/a |
| momentum | 49.5% | 49.8% | 46.4% to 53.2% | 44% | 41.9% | 56.0% | +0.702% | -0.373% |
| reversal | 50.6% | 50.3% | 46.9% to 53.6% | 56% | 44.1% | 58.1% | +0.372% | -0.668% |
| logistic | 52.1% | 52.9% | 49.3% to 56.4% | 39% | 44.8% | 58.0% | +1.174% | -0.006% |
| boosted trees **(chosen on validation)** | 52.2% | 54.3% | 51.9% to 56.8% | 40% | 46.8% | 59.4% | +1.483% | +0.407% |

Only the most confident calls of the chosen model (threshold fixed on validation):

| Calls kept | Validation acc. | Hold-out acc. | Hold-out 95% range | Hold-out calls | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % after costs | Spot long-only % after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| top 10% | 55.1% | 62.4% | 53.7% to 71.1% | 2,812 | 50% | 55.8% | 68.9% | +4.837% | +3.981% |
| top 2% | 55.7% | 58.4% | 39.3% to 77.5% | 255 | 51% | 46.9% | 70.4% | +5.221% | +5.871% |

Fine-tick coins only (13 coins whose price step is under 0.01% of price, so a one-step bounce can't pass for a forecast): hold-out 52.9% (50.2% to 55.5%), +0.975% per call after costs; most confident 2%: 55.0% on 20 calls, +3.524% after costs.

Coins at or above 62% on their own in the hold-out: **0** of 60; a coin-flip would put about **0.3** there by luck. Best: XLM 58%, GALA 58%, WIN 58%, FIDA 57%, NMR 57%.

**Verdict for 7d:** FAILS: 54.3% on the hold-out. No confident-call subset reached 62% on validation AND hold-out, so any high hold-out figure above is not evidence of skill (it was not there when the threshold was chosen).

### 30d ahead (1d bars)

Data: 60 coins, 130,072 calls, 2018-02-13 00:00 to 2026-11-08 00:00 UTC. Hold-out from 2024-09-02 00:00. Median size of the move being called: 17.083% (round-trip cost 0.20%).

Hold-out: 40.4% of calls went up, so the best constant guess (chosen with hindsight) already scores 59.6%.

| Model | Validation acc. | Hold-out acc. | 95% range | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % per call after costs | Spot long-only % per buy after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| always up | 42.3% | 40.4% | 29.7% to 51.2% | 100% | 40.4% | n/a | -0.030% | -0.030% |
| majority | 45.5% | 59.6% | 48.8% to 70.3% | 0% | n/a | 59.6% | +7.553% | n/a |
| momentum | 50.2% | 52.4% | 45.3% to 59.5% | 43% | 41.6% | 60.4% | +5.035% | +1.237% |
| reversal | 49.8% | 47.7% | 40.5% to 54.8% | 57% | 39.6% | 58.5% | +2.501% | -0.965% |
| logistic **(chosen on validation)** | 50.8% | 59.0% | 53.7% to 64.3% | 34% | 49.2% | 64.2% | +9.255% | +7.343% |
| boosted trees | 50.1% | 54.6% | 50.4% to 58.8% | 39% | 43.7% | 61.7% | +5.827% | +1.736% |

Only the most confident calls of the chosen model (threshold fixed on validation):

| Calls kept | Validation acc. | Hold-out acc. | Hold-out 95% range | Hold-out calls | Calls 'up' | Right when 'up' | Right when 'down' | Long/short % after costs | Spot long-only % after costs |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| top 10% | 50.4% | 73.6% | 65.0% to 82.2% | 2,651 | 7% | 65.1% | 74.2% | +18.693% | +38.455% |
| top 2% | 45.1% | 75.8% | 60.5% to 91.1% | 591 | 0% | 100.0% | 75.8% | +22.535% | +23.472% |

Fine-tick coins only (13 coins whose price step is under 0.01% of price, so a one-step bounce can't pass for a forecast): hold-out 53.4% (47.5% to 59.3%), +4.372% per call after costs; most confident 2%: 57.6% on 59 calls, +13.463% after costs.

Coins at or above 62% on their own in the hold-out: **20** of 60; a coin-flip would put about **7.3** there by luck. Best: GLMR 69%, ATOM 68%, QNT 67%, ALGO 66%, DOT 66%.

**Verdict for 30d:** FAILS: 59.0% on the hold-out. No confident-call subset reached 62% on validation AND hold-out, so any high hold-out figure above is not evidence of skill (it was not there when the threshold was chosen).

