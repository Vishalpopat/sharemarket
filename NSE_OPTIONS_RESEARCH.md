# NSE options: ten setups ranked by research evidence

**Research date: 5 December 2026.** Start with 12-1 momentum in F&O stocks for option buying and overnight NIFTY option selling with protective wings for defined-risk selling. The first has Indian equity data extending beyond publication; the second has peer-reviewed evidence in actual NIFTY options. If only end-of-day (EOD) data are available, test setups 1 and 3 first and use setup 9 as the simplest selling benchmark.

This is a research ranking, not a profitability ranking. I could not substantiate ten exact NSE option strategies with published, independent, after-cost, out-of-sample results. The ranking weighs Indian replication, post-publication observations, evidence in actual options, and similarity between the study and the proposed trade. The strikes and exits below are fixed test specifications, not parameters the studies proved optimal. **For every setup, the after-cost NSE win rate and expectancy in R per trade are unknown.** No new backtest was run for this report.

## Rules shared by all ten setups

- **Timing:** `t` is the signal session. Unless otherwise specified, compute signals after its close, fix strikes using that close, and enter at **15:25 IST on the next NSE session**. Exit at 15:25 on the specified session. With EOD chains, substitute the entry and exit sessions' settlements only for a **mark-to-mark simulation**. Those are not executable 15:25 fills. Setup 2 cannot be tested with EOD marks alone.
- **Expiry and strikes:** `M` is the earliest listed monthly expiry with **30-65 calendar days** remaining on entry. `S_t` is the raw spot close on `t`; `K(x)` is the listed strike nearest `x * S_t`, breaking ties toward the lower strike. `ATM = K(1.00)`. A **directional CE** is a long `K(0.95)` call; a **directional PE** is a long `K(1.05)` put. Moderately ITM options give a directional signal a fairer test than a cheap OTM option. Use the same expiry and one contemporaneous lot per leg. Skip unavailable contracts, collapsed wings, and credit spreads unless `0 < executable credit < maximum wing width`.
- **Stops, targets and time exits:** No discretionary stop, trailing stop or profit target on any setup. Use the scheduled exit. `H=20` means exit 20 NSE sessions **after** entry. For monthly trades, exit earlier if necessary at five NSE sessions before expiry. Do not model physical delivery of stock options as a cash payoff. The paid debit or the maximum spread width less credit is the contractual risk before fees. Daily bars cannot establish intraday stop fills.
- **Universe and ranks:** Use F&O eligibility, bans on new positions, listings, lot sizes and sector membership **as known on `t`**. Do not backfill today's stock list. Use corporate-action-adjusted closes `P` for return signals and raw spot for strikes; map open contracts through NSE adjustments. A decile contains `floor(N/10)` names, ranked across eligible names with the required data; break ties by symbol. No overlapping trades in the same setup and symbol. Report call and put results separately.

## 1. Stock 12-1 relative momentum

**Trade:** On the last NSE session of each month, rank stocks by `P[t-21] / P[t-252] - 1`. Buy directional CEs on the top decile and directional PEs on the bottom decile. Use `M`, `H=20`.

**Evidence:** [Agarwalla, Jacob & Varma (2013), IIM Ahmedabad Indian factor library](https://faculty.iima.ac.in/iffm/Indian-Fama-French-Momentum/). The Indian equity winner-minus-loser series covers October 1993 to December 2025, including observations after publication. The library discloses methodology and data revisions. This supports investigating the underlying signal, not a win probability for the options.

**Mechanism and failure:** Gradual adjustment to news can sustain relative performance. A market rebound can reverse the loser leg violently. A stock can outperform peers while falling in absolute terms: the factor wins, but the CE can lose. Expensive puts can consume the loser-side edge.

## 2. Overnight NIFTY short volatility with wings

**Trade:** Fix strikes at close `t`. Use `M`; sell ATM CE and ATM PE, buy `K(0.98)` PE and `K(1.02)` CE. Enter next session at 15:25; close all four legs the following session at **09:20 IST**. Require regular entry and exit sessions exactly one calendar day apart. Hold one overnight only; no futures hedge.

**Evidence:** [Bhat, Pandey & Nageswara Rao (2024)](https://doi.org/10.1002/fut.22512) found positive overnight and negative intraday returns to short NIFTY option strategies, replicating a day-night asymmetry previously seen in the US. Their [2017-2020 one-minute NIFTY trade dataset](https://doi.org/10.5281/zenodo.10899828) is public. Their delta-hedged finding is not a return estimate for a static iron butterfly.

**Mechanism and failure:** Sellers may earn compensation for bearing risk while the market is closed. Overnight jumps, expensive wings and wide opening quotes can overwhelm it. Four legs in and four out for one night make execution decisive. Do not substitute next-day settlement for the morning exit: that adds the very intraday exposure the study distinguishes.

## 3. Stocks near their 52-week high

**Trade:** At month-end rank `P[t] / max(P[t-251:t])`, including both endpoints. Buy directional CEs on the top decile; no PE leg. Use `M`, `H=20`.

**Evidence:** [Rajan Raju (2023), Indian equities, October 2004 to August 2023](https://doi.org/10.2139/ssrn.4587697), finds stronger subsequent equity returns near the high across several portfolio constructions. This is an Indian working-paper replication of an earlier US finding, not a held-out options test.

**Mechanism and failure:** Anchoring to the old high can slow adjustment to good news. Market reversals or expensive post-rally IV can erase the option edge. This overlaps with setup 1; success in both is not two independent discoveries.

## 4. Index time-series momentum

**Trade:** At month-end, separately for NIFTY, BANKNIFTY and FINNIFTY, buy a directional CE if `P[t] > P[t-252]`, a directional PE if below, and nothing if equal. Use `M`, `H=20`. Require actual index history and actual listed options.

**Evidence:** [Moskowitz, Ooi & Pedersen (2012)](https://research.cbs.dk/en/publications/time-series-momentum/) study 58 international futures/forwards, 1985-2009. [Hurst, Ooi & Pedersen (2017)](https://research.cbs.dk/en/publications/a-century-of-evidence-on-trend-following-investing/) extend trend evidence across global markets back to 1880. Neither is a live NSE options record.

**Mechanism and failure:** Slow adjustment and persistent hedging flows can sustain trends. Choppy markets and fast reversals generate losses. Three correlated Indian equity indices do not recreate a diversified futures portfolio. Theta can overwhelm a correctly signed but small move.

## 5. NIFTY turn of month

**Trade:** Signal on the third-last NSE session of the calendar month. Enter a directional CE on the second-last session at 15:25. Choose the earliest listed NIFTY expiry with 10-30 calendar DTE on entry. Exit on the third NSE session of the new month, `H=4`. This spans the last old-month return and the first three new-month returns.

**Evidence:** [Maher & Parikh (2013)](https://doi.org/10.1016/j.irfa.2013.02.011) find an Indian turn-of-month effect and increased institutional buying; the public abstract does not specify their sample dates. [McConnell & Xu (2008)](https://rpc.cfainstitute.org/research/financial-analysts-journal/2008/equity-returns-at-the-turn-of-the-month) study US equities in 1926-2005 and find the effect in 31 of 35 countries. Both concern underlying returns.

**Mechanism and failure:** Institutional demand is a plausible Indian explanation, not a proven universal cause. Four sessions of option carry and two spreads can outweigh a small drift. Crowding, events and expiry-calendar changes can shift the window. There are only twelve observations per year.

## 6. Buy relatively cheap stock volatility

**Trade:** At month-end compute `score = log(RV252 / ATM_IV_M)`, where `RV252 = sqrt(252) * sample_sd(last 252 daily log returns)` and both vols are annualized decimals. Among top-decile scores above zero, buy ATM CE plus ATM PE, using `M`, `H=20`; no delta rebalancing. Skip if expiry-specific ATM IV is unavailable.

**Evidence:** [Goyal & Saretto (2009), US single-stock options, 1996-2006](https://ideas.repec.org/a/eee/jfinec/v94y2009i2p310-326.html), find a return spread when sorting options on historical versus ATM implied volatility. A long-short portfolio result does not establish a profitable standalone long leg in India.

**Mechanism and failure:** Relative volatility mispricing or slow updating may leave options cheap. A past jump can inflate trailing RV without repeating. Both legs decay, and two wide spreads can erase the signal. A cheap relative rank need not mean a cheap absolute premium.

## 7. Stock industry momentum

**Trade:** At month-end compute `P[t] / P[t-126] - 1` per stock. Take the equal-weight mean by point-in-time NSE sector, using sectors with at least five eligible stocks. Buy directional CEs on all names in the highest-ranked sector and directional PEs in the lowest, `M`, `H=20`. Require two distinct sectors; break sector ties alphabetically.

**Evidence:** [Moskowitz & Grinblatt (1999), US stocks, 1963-1995](https://doi.org/10.1111/0022-1082.00146), document industry momentum. The NSE sector mapping and the option implementation are adaptations.

**Mechanism and failure:** News about demand or costs can diffuse across related firms. Sector rotation, policy announcements and crowded bank trades are major risks. Twenty bank calls on one date are approximately one sector bet, not twenty independent wins.

## 8. Sell relatively rich stock volatility with wings

**Trade:** Use setup 6's month-end score and expiry. After ranking, select bottom-decile scores below zero. Sell ATM CE and ATM PE; buy `K(0.95)` PE and `K(1.05)` CE. This is a credit iron butterfly, `H=20`.

**Evidence:** [Goyal & Saretto (2009), US options, 1996-2006](https://ideas.repec.org/a/eee/jfinec/v94y2009i2p310-326.html), support researching the rich side of the IV-RV sort. The Indian winged spread is unverified.

**Mechanism and failure:** Selling relatively expensive IV may earn a premium, but the wings buy part of it back. Earnings, takeovers and regulatory decisions can justify high IV even when trailing RV is low. Four-leg execution and delivery-period liquidity matter.

## 9. NIFTY monthly put credit spread

**Trade:** At month-end, sell `K(0.98)` PE and buy `K(0.95)` PE, expiry `M`, `H=20`. No VIX or trend filter. Preserve this unfiltered version as a benchmark.

**Evidence:** [Sankar, Ramachandran & Lukose (2020)](https://ideas.repec.org/a/eee/reveco/v70y2020icp321-334.html) find Indian variance risk is priced; they study synthetic variance exposures, not this spread. [Pillai (2026), NIFTY, January 2015 to April 2025](https://doi.org/10.2139/ssrn.6876580), a preprint, reports negative net annualized returns for all four short-volatility variants tested.

**Mechanism and failure:** Downside insurance demand is a reason to test the trade, not assume a profit. Crash gaps and repeated near-max losses in a bear market are the main risks. The hedge can be the richest part of the skew. The spread also has bullish delta; not every gain is a volatility premium.

## 10. NIFTY weekly iron condor

**Trade:** For each listed **non-monthly weekly** expiry `E`, signal at close `E-5` NSE sessions. Enter at 15:25 on `E-4`. Sell `K(0.99)` PE and `K(1.01)` CE; buy `K(0.97)` PE and `K(1.03)` CE, all expiring `E`. Close at 15:25 on `E-1`, `H=3`. No max-pain, PCR or VIX filter.

**Evidence:** [Angarkhe (2026), weekly NIFTY options, 2020-2026](https://doi.org/10.2139/ssrn.7733420), reports that only a short **strangle** cleared zero after multiple-testing correction. The same author's [wing-cost study, 2020-2026](https://doi.org/10.5281/zenodo.24580445), finds no tail-reduction rule confidently outperformed trading smaller on its chosen comparison. These are recent, non-independent working papers; neither validates this condor.

**Mechanism and failure:** Selling movement insurance can collect a premium in range-bound markets. A trend or gap quickly traverses a short strike; wings cap loss but can absorb much of the gross credit. Moving expiry to Tuesday changes weekend exposure at the same trading DTE. Pooling calendars can conceal failure.

## Measuring win rate and expectancy

Do not transfer a directional hit rate, factor return or naked-option win rate to these setups. For example, Pillai reports **91.6% winning months but -0.9% annualized** for its 6%-OTM naked put-write under its cost model. That is neither setup 9's win rate nor its expectancy.

```text
R_i        = realized rupee P&L after all costs / initial contractual max loss in rupees before fees
Expectancy = mean(R_i)
Win rate   = count(trades with strictly positive net P&L) / count(closed trades)
```

For a long option or straddle, the denominator is total debit times lot size. For these credit structures it is `(larger wing width - net credit) * lot size`. A 100-point-wide spread sold for 20 points risks 80 to make 20. If outcomes were limited to full wins and full losses, it would need 80% wins just to break even before costs. Scheduled early exits produce intermediate outcomes: use realized P&L, not that shortcut.

## Backtest protocol

1. **Validate the signal and the option separately.** Pre-2011 underlying history tests direction or ranking only. From 2011 onward replay the actual strikes and expiries. The project's [README](./README.md) says its existing engine tests the underlying and models option repricing; its displayed confidence is not an observed option win probability. For setups 1, 3, 4, 5 and 7, show underlying and option results side by side.
2. **Distinguish marks from fills.** OI is not volume. A settlement need not represent a trade near the close. Where possible require synchronized bid/ask quotes with one lot of displayed size per leg; buy at the ask and sell at the bid. Charge brokerage, exchange and regulatory fees, GST, stamp duty and STT at the rates applicable on the trade date and side. Report missing exits rather than silently deleting trades. Without quotes, publish the break-even round-trip friction per leg alongside the mark result and validate it against actual quotes before trusting it.
3. **Separate regulatory regimes.** Apply [SEBI's October 2024 circular](https://www.sebi.gov.in/legal/circulars/oct-2024/measures-to-strengthen-equity-index-derivatives-framework-for-increased-investor-protection-and-market-stability_87208.html) and [NSE's weekly-contract discontinuation circular](https://archives.nseindia.com/content/circulars/FAOP64506.pdf). Do not synthesize BANKNIFTY or FINNIFTY weeklies after their November 2024 discontinuation. Use [NSE's Tuesday-expiry revision](https://archives.nseindia.com/content/circulars/FAOP68747.pdf) and the actual contract master for transition dates and holidays. Report pre-weekly-rationalization, post-rationalization/pre-Tuesday, and Tuesday-contract results separately.
4. **Freeze the rules before inspecting the holdout.** One possible split: 2011-2018 for data and execution debugging, 2019-2022 for validation, 2023 onward as a historical holdout **only if not already used to select rules**. Data covered by a cited 2026 paper are not independent of that study. For genuinely new evidence, timestamp the specification and forward-test it. Report trade count, independent entry dates, net win rate, mean R with a date-block bootstrap interval, worst trade, worst month and drawdown. Correct for comparing ten rules; do not count same-day stock positions as independent market events.

**What to leave out initially:** PCR-above-1.3, max-pain and expiry-weekday pin trades. Aggregate OI does not identify who is long gamma. Observed strike clustering is not evidence that a trader can predict the settlement strike and profit after costs. Acquire synchronized open/close option quotes before optimizing setups 2 or 10.
