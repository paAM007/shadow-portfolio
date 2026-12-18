# How the simulation works

The aim is that a participant's result differs from the real fund's only because of their decisions. Money, flows, charges, settlement, valuation and limits all work as they do for the real scheme. This page describes each piece and says where the simulation is simpler than reality.

## The daily cycle

After the market closes, each trading day runs in the same order a fund's back office uses (`backend/src/shadowpf/domain/engine.py`):

1. **Settle what falls due.** Equity trades settle on T+1 and redemption payouts on T+2. Dividends and coupons are received on their pay dates.
2. **Pay expenses.** Last month's accrued expenses are paid on the first NAV day of a new month.
3. **Corporate actions, coupons and maturities, TREPS interest.** Cash left over is swept into TREPS.
4. **Fill orders.** Orders fill at today's close, capped at 20% of the day's volume, with square-root market impact: impact = η · σ · √(quantity / average daily volume). Every charge is applied on each fill. Size that does not fill carries over until the order expires.
5. **Derivatives.** Futures are marked to market daily, and expiring contracts are settled.
6. **Value and strike NAVs.** The day's valuation is the starting point:
   - Equities are valued at the exchange close.
   - Bonds and money market instruments are valued at the prices supplied, plus interest accrued.
   - Futures are valued at the settlement price.

   Each plan's TER then accrues daily (TER × days / 365), and the NAV per unit of each plan is struck.
7. **Investor flows.** The real fund's subscriptions, SIPs and redemptions for the day are scaled to this portfolio's size and applied at the day's NAV (see below).
8. **Check limits.** Every investment limit is evaluated:
   - A new breach caused by market moves opens a passive breach with a cure date (30 business days by default, set per rule).
   - Breaches that clear are closed.

The order ticket runs the same valuation and limits on a hypothetical post-trade book, which is how it shows exactly what an order would do before it is placed.

## Plans

Direct and Regular plans share one pool of assets. They differ only in TER, so each has its own NAV. Leaderboards use the primary plan, which is Direct by default.

## Investor flows

The real fund's flows are mirrored **as a share of its net assets** (`flows.py`). If the real fund receives subscriptions equal to 0.2% of its AUM, each shadow portfolio receives 0.2% of its own. A participant who has done better therefore gets proportionally larger flows, and one who has fallen behind is not hit by outsized redemptions. Everyone faces the same pattern of cash coming in and going out, at the same moments, and has to manage it. An `absolute` mode, which copies rupee amounts, is available.

Units are issued and cancelled at the day's NAV. Redemption proceeds leave on T+2. Exit load stays in the scheme.

## Costs

Since 1 April 2026, statutory levies and brokerage sit outside the base expense ratio and are charged at actual cost (SEBI (Mutual Funds) Regulations, 2026). The platform charges each of them on every fill (`costs.py`):

- brokerage
- STT
- stamp duty
- exchange transaction charges
- SEBI turnover fee
- GST on brokerage and fees

Dealer markets (bonds, money market) pay a half-spread in the price instead of exchange charges. Overseas trades pay a currency spread. All rates are configurable in the scheme file, because budgets and exchange circulars change them.

## Investment limits

Limits live in a rule pack (`backend/src/shadowpf/rulepacks/flexi_cap.yaml`). Each rule has a type, a limit, a direction, a severity and a citation.

| Severity | Effect of an order that would create or worsen a breach |
|---|---|
| hard (SEBI) | Rejected |
| soft (house) | Allowed only with a written reason, which is sealed in the journal and visible to compliance |

A breach that markets cause without any trade is a passive breach. It must be cured by its cure date and is reported to leadership. Each order is compared on the rupee amount of the breach, so a passive breach in one stock does not block unrelated trades.

## Decision journal

Every order carries a thesis (at least 40 characters), a conviction from 1 to 5, an expected holding horizon and an exit trigger. The entry is written before the order, in the same database transaction. It joins a per-portfolio hash chain, and a database trigger refuses any later update or delete. Follow-up notes are append-only too.

Each decision is scored from the day it was made: the instrument's return against the benchmark's over the same days. This is what produces hit rates and the correlation between conviction and outcome.

## Analytics

All performance comes from NAV per unit, so it is time-weighted and unaffected by flows, which is the basis SEBI requires funds to report on (`analytics.py`).

- **Annualising.** Returns use 252 sessions a year for volatility. Returns are compounded (CAGR) once a series is longer than a year, and simple before that. The risk-free rate defaults to 6.5% and is configurable.
- **Risk measures.** Volatility, Sharpe, Sortino, maximum drawdown, and, against the real fund or the index, tracking error, information ratio, beta and alpha.
- **Is it luck?** Each excess return comes with a 90% range from a moving-block bootstrap of daily active returns (blocks of 10 days, 2,000 resamples), together with a t-statistic. Over one year, most differences between good managers will not be statistically clear, and the leaderboard says so rather than ranking noise.
- **Attribution.** Brinson-Fachler attribution against the real fund, computed daily by asset class and sector and linked over the period with Carino's method. It splits the difference into allocation, selection, trading costs and fees, and a residual for timing and flows within the day.

## Known simplifications

- **Fills at the close.** No intraday prices. Orders fill at the next close, with volume caps and impact. A real dealer might do better or worse within the day.
- **Free data has gaps.** NSE's end-of-day files carry no sector or market-cap classification, total-return index levels, bond valuations or corporate actions. These come from the AMC's own files or a vendor (see [data.md](data.md)). Without a TRI file the benchmark cannot be computed and the day will not run.
- **Flows come from the registrar.** AMFI publishes NAVs, not daily flows. Without the AMC's registrar data, a day's flows are treated as zero and AUM is rolled forward from NAV.
- **No securities lending, no IPO allotments, and no primary issues of bonds.**
- **Market impact is a model.** It has one parameter and is calibrated conservatively.
