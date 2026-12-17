# Macro, fundamentals and news: the layers added on top of v5

The weekly check of v5 is purely technical: SPY regime, a breakout above the 10-session high, five guardrails, a fixed stop and a fixed exit date. This page covers what was added in December 2026, why, and what the backtest said about it.

**Short version:** the analysis can now be asked for a horizon, and it adds a macro layer, a fundamental red-flag sheet and recent news. All of that is information. The macro filters that sound sensible were each measured as a v5 filter, with the pass criterion written in the code before the run, and none passed. Three of them made the system measurably worse.

## What each horizon reads

| Horizon | Layers | Verdict |
|:---|:---|:---|
| Short (1 to 4 weeks) | Macro layer, the full v5 check, macro events within 20 sessions, next earnings, news and filings of the last 7 to 14 days | BUY / NO BUY: v5 is the only measured part |
| Medium (1 to 3 months) | The above, plus relative strength against SPY and the sector ETF over 3 and 6 months, the last earnings surprise, EPS revisions and recommendation changes | FOR / AGAINST / NO EDGE, labelled as a read with no measured rule |
| Long (3 to 6 months or more) | The above, plus debt against cash, free cash flow of the last 4 quarters, margins and their trend, valuation against its own history, annual dilution, runway and going concern | same as medium |

Scripts: `macro/macro_brief.py` (FRED series, SPY regime and `macro/calendar.json`) and `fundamentals/red_flags.py TICKER --horizon short|medium|long` (yfinance and SEC EDGAR). Every line carries its source and date. The rules and the output format are in `trading_system.md` §HZ.

Sources are ranked: official (Fed, BLS, BEA, FRED, SEC EDGAR) > company releases and filings > data providers (TradingView, yfinance) > recognized news agencies > forums. Forums are never data.

## Why each datum is there

| Datum | Horizon | What the literature found | How it is used |
|:---|:---|:---|:---|
| Pre-FOMC drift | short | Lucca and Moench (Journal of Finance, 2015) found stocks rising ahead of FOMC announcements. Kurov, Wolfe and Gilbert, "The Disappearing Pre-FOMC Announcement Drift", Finance Research Letters 40 (2021), DOI 10.1016/j.frl.2020.101781: essentially gone after 2015 | the calendar is context; skipping entries near FOMC was measured below |
| Post-earnings drift | short, medium | Martineau, "Rest in Peace Post-Earnings Announcement Drift", Critical Finance Review 11(3-4), 2022: gone outside microcaps | the last surprise is shown as context, never as a signal |
| Price momentum, 3 to 12 months | medium | Jegadeesh and Titman, Journal of Finance 48(1), 1993. It crashes in panic states and in rebounds after declines: Daniel and Moskowitz, "Momentum Crashes", Journal of Financial Economics 122(2), 2016 | relative strength against SPY and the sector |
| Estimate revisions | medium | Chan, Jegadeesh and Lakonishok, Journal of Finance 51(5), 1996: earnings momentum and revisions add to price momentum | 90-day EPS revision, flagged only with 3 or more analysts |
| Recommendation changes | medium | Womack, Journal of Finance 51(1), 1996: new sell recommendations drift about -9% over six months; new buys about +2.4%, short lived | upgrades and downgrades in 90 days |
| Balance sheet quality | long | Asness, Frazzini and Pedersen, "Quality Minus Junk", Review of Accounting Studies 24(1), 2019 (disputed by Hou, Mo, Xue and Zhang) | free cash flow, margins, debt against cash |
| Share issuance | long | Pontiff and Woodgate, Journal of Finance 63(2), 2008: net issuance predicts lower returns | red at +20% shares in a year, yellow at +5% |
| Going concern | long | Kausar, Taffler and Tan, Journal of Accounting Research 47(1), 2009: about -14% drift in the year after a first going-concern opinion, hard to exploit after costs | red flag from the last 10-K or 20-F |
| Insider trades | medium, long | Lakonishok and Lee, "Are Insider Trades Informative?", Review of Financial Studies 14(1), 2001, DOI 10.1093/rfs/14.1.79: purchases are informative, sales are not | open-market purchases green; sales only noted |
| Recession signal | all | The Sahm rule (FRED series SAHMREALTIME): the 3-month average unemployment rate 0.5 points over its low of the prior 12 months. It fired at 0.54 in July 2024 without a recession | one line of the macro layer |

The thresholds for the VIX (15, 20, 30) and the high yield spread (3.5, 5, 7) are market conventions, not measured here, and the brief says so.

## The filter study

`backtest/macro_filters.py` adds each filter to the v5 rules of `backtest/backtest_wsp.py` (entry at the next open, stop at 1.5x ADR20, sale after 20 sessions) and compares the trades it keeps with the ones it removes. The options live in the engine's `BASE` config (`vix_max`, `credit_max`, `event_skip`, `event_kinds`, `sector_rs`) and are off by default.

**The criterion, in the code before the first run.** K = the trades a filter keeps, X = the v5 trades it removes, V0 = all v5 trades. A filter becomes a candidate rule only if all four hold:

1. exp(K) >= exp(V0) + 0.05R, with n(K) >= 1,000.
2. Welch t of exp(K) minus exp(X) > 2.
3. alpha(K) >= alpha(V0) + 0.05R, where alpha is the R of a trade minus the R of the same notional in SPY over the same days.
4. exp(K) >= exp(V0) in at least 8 of the 12 calendar years 2015 to 2026.

With eleven filters tested at once, a t under about 2.6 is within what chance produces.

Design choices that avoid look-ahead:

- The VIX is the close of the signal day. The credit spread is Moody's Baa minus the 10-year Treasury (FRED `BAA10Y`) of the previous session: the ICE high yield series on FRED only covers the last three years.
- FOMC statements come out at 2 pm ET, after an entry at the open, so the entry day counts as "near FOMC". CPI comes out at 8:30 am ET, before the open, so only the days after the entry count.
- Event dates come from `macro/historical_events.json`, read from the Fed and BLS archives. Unscheduled FOMC meetings are left out because nobody knew them in advance.
- Sectors come from yfinance (`backtest/sectors.py`, `backtest/sectors.json`), mapped to the SPDR sector ETFs.

**Run of 17 December 2026**, signals from 2015 to 2026, 460 tickers. V0 (v5 with no filter): 8,756 trades, expectancy +0.054R (t 2.69), alpha -0.002R, positive in 6 of 12 years.

| Filter | Kept | Removed | Exp. kept | Exp. removed | t kept minus removed | Alpha change | Years at or above V0 | Verdict |
|:---|---:|---:|---:|---:|---:|---:|---:|:---|
| VIX at most 20 | 7,301 | 1,455 | +0.000R | +0.328R | -5.61 | -0.035R | 7 of 12 | fails |
| VIX at most 25 | 8,336 | 420 | +0.049R | +0.163R | -1.04 | +0.000R | 11 of 12 | fails |
| VIX at most 30 | 8,716 | 40 | +0.055R | -0.177R | +1.01 | +0.001R | 12 of 12 | fails |
| Baa minus 10y at most 2.5 | 7,961 | 795 | +0.055R | +0.045R | +0.14 | +0.002R | 10 of 12 | fails |
| Baa minus 10y at most 3.0 | 8,734 | 22 | +0.055R | -0.321R | +1.30 | +0.000R | 12 of 12 | fails |
| No FOMC or CPI within 1 session | 7,803 | 953 | +0.039R | +0.177R | -1.95 | -0.009R | 6 of 12 | fails |
| No FOMC or CPI within 2 sessions | 7,174 | 1,582 | +0.030R | +0.165R | -2.36 | -0.018R | 7 of 12 | fails |
| No FOMC within 2 sessions | 8,031 | 725 | +0.057R | +0.025R | +0.43 | +0.005R | 9 of 12 | fails |
| No CPI within 2 sessions | 7,875 | 881 | +0.027R | +0.301R | -3.47 | -0.023R | 4 of 12 | fails |
| Sector ETF beats SPY over 3 months | 4,642 | 4,114 | +0.049R | +0.060R | -0.26 | +0.008R | 7 of 12 | fails |
| Sector ETF beats SPY over 6 months | 4,616 | 4,140 | +0.023R | +0.090R | -1.66 | -0.021R | 7 of 12 | fails |

None passes, and none comes close to the first condition: the best filter adds 0.003R of expectancy against the 0.05R required. Three make the system measurably worse. Capping the VIX at 20 removes the trades that did best (+0.328R, t -5.61). Skipping entries within 2 sessions after a CPI release removes trades that made +0.301R (t -3.47). The combined FOMC and CPI skip of 2 sessions does the same at t -2.36. The caps that look harmless (VIX at 30, Baa spread at 3.0) remove 40 and 22 trades, too few to matter. Requiring a strong sector halves the trades without improving the ones left.

In this sample, a breakout bought when the market was nervous did better than one bought in calm, which is the opposite of what the filters assume. That is a measurement on a survivor-biased universe, not a new rule: it would need its own pre-registered test before anyone acts on it. V0 by year: 2015 -0.02R, 2016 -0.14R, 2017 +0.34R, 2018 -0.43R, 2019 -0.03R, 2020 +0.23R, 2021 +0.10R, 2022 -0.28R, 2023 +0.39R, 2024 +0.13R, 2025 +0.04R, 2026 -0.04R. To reproduce: `backtest\.venv\Scripts\python.exe backtest\macro_filters.py` (about 10 minutes on the first run, while it downloads the bars).

Read with the usual biases in mind: the universe was picked with today's data (survivor bias, which pushes every number up), and eleven comparisons were made on it.

## A rule that needed no backtest

Every new buy, in any horizon, carries a GTC stop at 1.5x ADR20 from the fill, placed the same day, and a maximum dollar loss written down before the order (`trading_system.md` §2.4). It is the same stop v5 already used, extended to any buy outside the weekly check, because the losses it prevents are the ones that happen outside the system.

## Limits

- yfinance is free and unofficial. Some fields are wrong or stale: `info['freeCashflow']` can disagree with the cash flow statement (the sheet uses the statement), a foreign semiannual filer has no quarterly data and often no earnings date, and the share count of a company with two share classes may count both.
- EDGAR needs `SEC_USER_AGENT` (name and email). Without it, the sheet skips issuance filings, the going-concern search and Form 4, and says so as a yellow flag.
- The going-concern check is a text search of the last annual report. It is a pointer to the document, not a reading of it.
- `macro/calendar.json` was read from the official pages on the date in its `verified_on` field. The Fed marks future meetings as tentative; re-check the calendar once a month.

## Not built yet

- **Point-in-time fundamentals for the backtest.** The SEC XBRL `companyfacts` API returns every reported value with the date it was filed, which is what a backtest needs to use a number only after it was public. Foreign filers (20-F, IFRS tags) need their own tag map. Adding a `fundamentals_ok` filter next to the macro ones would take a few days of work.
- **What stays missing without paying:** prices of delisted stocks (the survivor bias of the universe) and a history of estimate revisions (yfinance only keeps the last 90 days). Paid providers that offer them exist; none was needed to reach the conclusions above.
