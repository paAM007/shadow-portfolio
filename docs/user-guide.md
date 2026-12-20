# User guide

This guide explains how Shadow Portfolio works for everyone who uses it: who the users are, every screen, what happens each evening, how people are scored, where the data comes from, and how it is kept secure. To install it, see the [setup guide](setup.md).

The screenshots come from the built-in demo. It runs on real public market data, with Parag Parikh Flexi Cap Fund as the example real fund. The fund managers and staff are fictional. Shadow Portfolio is not affiliated with or endorsed by PPFAS Asset Management or Parag Parikh Mutual Fund; see the [disclaimer](#disclaimer).

**Contents:** [The idea](#the-idea) · [Who uses it](#who-uses-it) · [Fund manager](#a-fund-managers-screens) · [Every evening](#what-happens-every-evening) · [Leadership](#leadership) · [Compliance](#compliance) · [Operations](#operations) · [Programme office](#programme-office) · [Scoring](#how-people-are-scored) · [Data](#where-the-data-comes-from) · [Security](#how-it-is-kept-secure) · [Running a programme](#running-a-programme) · [Limits](#what-it-does-not-do-yet)

## The idea

Interviews and past track records are hard to compare. Shadow Portfolio gives every candidate the same live job on paper, so that if one does better than the real fund, it can only be because of what they decided.

1. **Pick a real scheme.** For example a Flexi Cap fund, with its plans, TER, benchmark and investment limits.
2. **Copy it for each person.** Everyone starts from the fund's holdings and net assets on day one.
3. **Mirror real life every day.** The real fund's investor flows, every charge and every limit apply to each copy.
4. **Record every decision.** Each order carries a written reason, sealed when it is placed.
5. **Judge on evidence.** After a year, compare returns, risk, luck against skill, and the reasoning behind the results.

A run is called a **programme**: one scheme, a start date, an end date at least a year later, and the people leadership chose. Each person's copy is a **shadow portfolio**. No real money moves and no order reaches a broker or an exchange.

## Who uses it

There are five roles. What each role can see is enforced by the database itself (PostgreSQL row-level security), not only by the screens. A fund manager cannot see another manager's portfolio even by calling the API directly.

| Role | Who | Sees and does |
|---|---|---|
| Fund manager (`participant`) | The candidate. In the demo, P-01 to P-12. | Runs their own portfolio: orders, cash, journal. Sees the real fund's asset mix (or its holdings, if the programme allows). Never sees another manager's portfolio or name, only codes, and never sees leadership's calls on them. |
| Leadership (`reviewer`) | CIO and investment committee. | Every portfolio by name, the leaderboard, attribution and the board report. Records a call on each manager. Results are live, as of the last month end, or only at the end, as the programme sets. |
| Compliance (`compliance`) | Checks limit overrides and breaches. | Everything, always, including every journal. Decides on overrides and breaches. The audit trail. |
| Operations (`operator`) | Runs the platform. | Each evening's run and data freshness, and the audit trail. No results. |
| Programme office (`admin`) | Sets things up. | People and roles, programmes, and AI summary settings. Never sees results. |

![Demo sign-in page](images/guide/signin.jpg)

*The demo's sign-in page lets you pick any person to see the product through their eyes. A real deployment signs people in through single sign-on instead.*

## A fund manager's screens

Five pages, in the order a manager uses them.

### Overview: where do I stand?

![Fund manager overview](images/guide/m-overview.jpg)

The headline says in one line how far ahead of or behind the real fund the manager is since the start. Below it:

- NAV per unit and today's change, net assets, return since the start, tracking error
- investment limits: how many are breached or close
- growth against the real fund and the index, and the asset mix against the fund's
- the NAV build-up, as a fund office would show it: holdings, cash, receivables, payables and accrued expenses
- any request from compliance, at the top until it is answered

### Holdings: what do I own?

![Holdings](images/guide/m-holdings.jpg)

Every position by asset class, with sector, market-cap size, value, weight of NAV and the gain or loss not yet booked. Tables sort by any column.

### New order: every order is checked before it is placed

![Order ticket with pre-trade check](images/guide/m-order.jpg)

The manager picks an instrument, buy or sell, a size (in rupees or quantity) and how many sessions the order stays valid. While they type, the **pre-trade check** runs the order on a copy of the book and shows:

- **Costs:** brokerage, STT, stamp duty, exchange and SEBI fees and GST, plus estimated market impact
- **Impact on the book:** the instrument's weight, the equity share and liquid assets, before and after
- **Every limit:** which ones the order would breach or bring close

The **decision journal** entry is required: a **thesis** (why this, why now; at least 40 characters), a **conviction** from 1 to 5, an expected **holding horizon** and an **exit trigger** (what would prove them wrong).

| Limit type | What happens to an order that would create or worsen a breach |
|---|---|
| Hard (SEBI) | Rejected. |
| Soft (house rule) | Allowed only with a written reason. Compliance must decide on it. |
| Passive breach | Prices moved a holding over a limit without a trade. It gets a cure date (30 business days by default, set per rule). |

### Cash and liquidity: could I pay investors who redeem?

![Cash and liquidity](images/guide/m-liquidity.jpg)

- **Liquidity ladder, T to T+3:** cash today and over the next three settlement days, after trades, investor flows and income, against a cash floor
- **Redemption stress test,** in the style AMFI uses: days to sell 25% and 50% of the portfolio, and the worst three-day outflow
- **Unit flows** over the last 30 sessions, mirrored from the real fund
- **Corporate actions** such as dividends and splits

### Decision journal: why I did what I did

![Decision journal](images/guide/m-journal.jpg)

Every order's reasoning, in order. An entry is sealed when it is written: it can never be edited or deleted, and each entry is chained to the one before by a hash, so tampering shows.

- Each decision is scored from its own day: the instrument's return against the benchmark since then.
- **Decision quality** shows hit rate and average excess by conviction, so you can see whether high-conviction calls really did better.
- The manager adds follow-up notes and answers compliance here, and can ask for an AI summary of their own journal if AI summaries are on.

## What happens every evening

After the market closes (23:15 IST by default, once AMFI has published NAVs), the platform runs each trading day in the order a fund's back office would:

1. **Settle what falls due.** Equity trades settle on T+1, redemption payouts on T+2, dividends and coupons on their pay dates.
2. **Pay expenses.** Last month's accrued expenses are paid on the first NAV day of a new month.
3. **Corporate actions, coupons and maturities.** Spare cash is swept into TREPS and earns interest.
4. **Fill orders** at the day's close, up to 20% of the day's volume, with market impact that grows with order size. What does not fill carries over while the order is valid. Every charge is applied.
5. **Derivatives.** Futures are marked to market and expiring contracts settle.
6. **Value and strike NAVs.** TER accrues for the day and a NAV per unit is struck for each plan. Direct and Regular plans share one pool and differ only by TER.
7. **Investor flows.** The real fund's subscriptions, SIPs and redemptions for the day are applied as the same share of net assets, at the day's NAV.
8. **Check limits.** New passive breaches get a cure date; cleared ones close.

Flows are mirrored as a share, not in rupees: if the real fund receives subscriptions of 0.2% of its assets, every shadow portfolio receives 0.2% of its own. Everyone faces the same pattern of cash in and out, and someone who has fallen behind is not hit harder.

## Leadership

Leadership needs three answers: who is ahead, can we trust the lead yet, and why. Then it records a decision.

### Overview

![Leadership overview](images/guide/l-overview.jpg)

The headline names the leader, the size of the lead a year, and whether anyone is clearly ahead. Key figures follow: how many are ahead of the fund, the median manager, the real fund's return, the best information ratio, fund size and open breaches. **Today** lists the top three, compliance decisions waiting and breaches open. Charts show the growth of every portfolio and risk against return. Every view can compare with the real fund or with the index.

### Leaderboard

![Leaderboard](images/guide/l-leaderboard.jpg)

Rank by return, excess return, information ratio or Sharpe. Each manager has a **verdict** (clearly ahead, clearly behind, or too close to call), excess return a year with its 90% range, leadership's current call and breaches. **Show all measures** adds volatility, tracking error, active share, turnover, hit rate and worst fall. **Download CSV** exports the table, including leadership's calls.

### Manager panel

![Manager panel](images/guide/l-focus.jpg)

Select a manager to see:

- **Where it came from:** the difference with the real fund split into allocation (sector bets), selection (stock picks), costs and fees, and timing
- **Top segments:** the sectors that added or cost the most
- **Leadership's call:** hire, shortlist, watch or not now, with a written reason. A new call is added to the history and never replaces it. Each is signed, recorded in the audit trail, shown only to leadership, and carried into the board report.
- **AI summary** (if switched on): how they decide, what has worked, their discipline, and questions for the next review
- **Open portfolio,** to see everything the manager sees

### Limit breaches

![Limit breaches](images/guide/l-breaches.jpg)

Each breach with its rule, how far over it went, the limit, when it opened, its cure date and compliance's decision.

### Board report

![Board report](images/guide/l-report.jpg)

A one-page report for the board: a short summary, managers ranked by information ratio against the real fund, what the top three did differently, leadership's calls, and how to read the numbers. It prints to A4 or saves as PDF.

## Compliance

### Decisions to make

![Compliance queue](images/guide/c-queue.jpg)

Each house-limit override and each breach lands here. Compliance reads the manager's reason and decides:

- **Accepted**
- **Action required:** the manager sees the request at the top of their portfolio and journal
- **Escalated** to the CIO or risk committee

Each decision needs a written reason and is signed. Decisions can be revisited and the history is kept. Items waiting longer than 5 days (`SHADOWPF_REVIEW_SLA_DAYS`) are marked late.

### Audit trail

![Audit trail](images/guide/c-audit.jpg)

Every sign-in, order, decision, evening run, export and setup change. Each record seals who, what and when, and is chained to the one before. **Verify** rechecks the whole chain; **Export** lets anyone check it outside the platform. Filter by person, portfolio, action and date. Operations can see it too.

## Operations

![Operations](images/guide/o-ops.jpg)

- A headline saying whether everything is up to date
- Each programme's last closed day and whether it is behind
- Each data feed's latest date: prices, FX, the trading calendar, the fund's NAV, the benchmark
- Recent runs and any failures, and equities still without a sector

If data is stale or a run failed, staff see a banner across the app, and a Teams, Slack or Google Chat message can be sent.

## Programme office

The programme office sets things up and never sees results.

![People and roles](images/guide/a-people.jpg)

**People and roles.** Add people with their single sign-on identity and give them roles. People who sign in before being added appear here with no role.

![Programmes](images/guide/a-programmes.jpg)

**Programmes.** Pick the scheme, the dates (at least a year apart) and the visibility settings, add the fund managers, then start. A programme stays a draft until it starts.

| Programme setting | Options | What it means |
|---|---|---|
| How managers start | `copy` (default) or `cash` | From the real fund's holdings on day one, or from all cash |
| What managers see of the real fund | `none`, `mix` (default), `holdings` | Nothing, its asset-class mix, or its full holdings |
| What leadership sees | `live`, `monthly`, `end` | Results as they happen, as of the last month end, or only after the programme closes. Compliance always sees everything. |

![AI summaries settings](images/guide/a-ai.jpg)

**AI summaries** are off until the programme office switches them on. Choose Anthropic (Claude), OpenAI, Azure OpenAI, Google Gemini, or a model you host yourself (any OpenAI-compatible server such as Ollama or vLLM, so journals never leave your network).

- The API key goes straight into the vault, never into a file or the database, and is never shown again.
- A manager, leadership or compliance can ask for a summary. It is written from the manager's newest 200 journal entries.
- Each summary is kept, with who asked and when. A manager sees only summaries they asked for.
- The model is told never to give investment advice or invent facts, and journal text is treated as data, not instructions.
- Each person can ask for 20 summaries an hour (`SHADOWPF_AI_REQUESTS_PER_HOUR`).

## How people are scored

All performance comes from NAV per unit, so investor flows do not distort it. This is the time-weighted basis SEBI requires funds to report on.

- **Return and risk:** return since the start and a year; volatility, Sharpe and Sortino (against a 6.5% risk-free rate, configurable); worst fall (maximum drawdown). Against the real fund or the index: tracking error, information ratio, beta, alpha and active share.
- **Where the difference came from:** Brinson-Fachler attribution against the real fund, by asset class and sector each day, linked over the period. It splits the gap into allocation, selection, costs and fees, and timing (trades and flows within the day).
- **Decision quality:** each journal entry is scored from its own date against the benchmark. That gives hit rates, whether higher conviction did better, and how often a person overrode a house limit.
- **Skill or luck:** over one year, most gaps between good managers are noise. Each excess return gets a 90% range from a block bootstrap of daily results (blocks of 10 days, 2,000 resamples). Only when the whole range is above zero is someone **clearly ahead**; when it is wholly below zero, **clearly behind**; otherwise **too close to call**.

## Where the data comes from

| Data | Built in, free | Otherwise |
|---|---|---|
| Equity, ETF, REIT and InvIT prices and volumes | NSE daily bhavcopy | Files or a vendor plug-in |
| Futures and options settlement prices | NSE F&O bhavcopy | Files or a vendor plug-in |
| Price indices (Nifty 50, Nifty 500 and others) | NSE index close file | Files |
| The benchmark's total-return index | Not in NSE's daily files | From NSE Indices or a vendor |
| The real fund's NAV per plan | AMFI NAV file | File |
| The real fund's assets and daily flows | Not published daily | From the registrar (CAMS or KFintech) |
| Bond, T-bill, CP and CD valuations | Not free | From valuation agencies via a vendor |
| FX rates, corporate actions | Not in a usable form | Files |
| Sector, market-cap category, issuer, group, rating | Not in exchange files | The fund house's instrument master |

When the fund house does not supply the missing pieces, the nightly load can fill them from free public sources (described in [data.md](data.md)), and notes each one in its report. Loaders read columns by name and stop loudly if a file's format changes. If a day's data is missing, the run stops at that day and picks up the next evening.

## How it is kept secure

- **Sign-in:** single sign-on with OpenID Connect, through the bundled Keycloak or the fund house's own provider (Microsoft Entra ID, Okta and others). The bundled Keycloak requires two-factor sign-in with an authenticator app. Idle sessions sign out after 15 minutes, with a one-minute warning.
- **Demo mode:** the one-click sign-in is for demos only. It must be switched on twice on purpose, shows a "Demo mode" banner on every page, and a production setup refuses to start with it.
- **Roles enforced by the database:** PostgreSQL row-level security, not only the screens.
- **Secrets in a vault:** database passwords, the sign-in key, AI keys and the Keycloak admin password are generated on the first start and kept in a bundled OpenBao vault, never in settings files, images, the database or logs.
- **Tamper-evident records:** the audit trail, journals, notes, fills, compliance decisions, leadership's calls and AI summaries can only be added to; the database refuses edits and deletes. The audit trail and journals are hash-chained.
- **Hardened by default:** read-only containers running as non-root with no Linux capabilities, a strict Content Security Policy, rate limits, and spreadsheet-formula protection in exports. Every change runs the full test suite and a CodeQL scan.

## Running a programme

1. **Install** with Docker Compose and connect single sign-on. See the [setup guide](setup.md).
2. **Make yourself programme admin.**
3. **Load the instrument master:** sector, market-cap category, issuer, group, rating, bond and derivative terms.
4. **Load the scheme:** plans and TERs, the benchmark, the rule pack, flows, execution and liquidity settings. **Have compliance review the rule pack first.** It is pinned when loaded, so later edits to the file cannot change a running programme.
5. **Load the start date's data:** market data, the real fund's numbers, and its latest portfolio disclosure.
6. **Add people and create the programme** in Administration, then add each fund manager. They get codes P-01, P-02 and so on.
7. **Start.** Day zero is created for every portfolio and the real fund. From then on it runs every evening by itself.
8. **During the year,** managers trade, compliance decides, leadership watches and records its calls, and operations watches the runs.
9. **At the end,** close the programme. Results, journals and the audit trail stay available, read-only.

The commands for each step are in [running-a-programme.md](running-a-programme.md).

## What it does not do yet

- **Fills at the close.** There are no intraday prices. Orders fill at the next close, with volume caps and a market-impact model.
- **Some data must come from the fund house:** the benchmark's total-return index, daily flows from the registrar, bond valuations and the instrument master.
- **Not yet used in a live programme.** The NSE and AMFI loaders have been run against live files, but not yet through a real year-long programme.
- **Not modelled:** securities lending, IPO allotments and new bond issues.

More detail: [how the simulation works](how-it-works.md).

## Disclaimer

Shadow Portfolio is an independent open-source project. It is not affiliated with, endorsed by or sponsored by PPFAS Asset Management or Parag Parikh Mutual Fund, or by SEBI, AMFI, NSE or BSE. The demo uses Parag Parikh Flexi Cap Fund only as an example, built from its public disclosures and AMFI NAVs. Nothing here is investment advice or a recommendation to buy or sell any security or fund. Past performance, real or simulated, does not indicate future results.
