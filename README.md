# Shadow Portfolio

**Let the people you are considering for fund management run a real scheme on paper for a year, under the same money, flows, costs and SEBI limits as the actual fund, and judge them on evidence.**

Shadow Portfolio is an open-source platform that a mutual fund house hosts itself. Each person chosen by leadership gets a paper copy of a live scheme: same starting book, same net assets, same subscriptions, SIPs and redemptions, same TER, same transaction charges, and the same SEBI and house investment limits checked before every order. Every order carries a written thesis that is sealed when it is placed. After a year or more, leadership compares everyone against the real fund and the benchmark, with risk-adjusted returns, attribution and a record of every decision.

![Leadership overview: who leads, what needs attention today, growth and risk against the real fund](docs/images/leadership.png)

| Leaderboard with a verdict on luck versus skill | Compliance queue |
|---|---|
| ![Leaderboard](docs/images/leaderboard.png) | ![Compliance queue](docs/images/compliance.png) |
| **A fund manager's portfolio** | **Order ticket with live pre-trade checks** |
| ![Portfolio overview](docs/images/portfolio.png) | ![Order ticket](docs/images/order-ticket.png) |

The screenshots use the built-in demo programme. It runs on real, public data: every NSE session's prices, the Nifty 500 universe, and Parag Parikh Flexi Cap Fund as the real fund (its NAVs from AMFI and its monthly holdings from the AMC's disclosures). The twelve fund managers, the AMC staff and their decisions are fictional. `SHADOWPF_DEMO_DATA=sample` swaps in an offline, entirely synthetic market.

## What it simulates

- **The whole scheme, not just stocks.** Domestic and overseas equity, G-secs, SDLs, corporate and PSU bonds, T-bills, CP, CD, TREPS, REITs and InvITs, index and stock futures and options. Direct and Regular plans share one pool and differ only by TER.
- **Investor flows.** The real fund's subscriptions, SIPs and redemptions are mirrored as a share of its net assets. Units are issued and cancelled at the day's NAV, and redemptions are paid on T+2.
- **Realistic execution.** Orders fill at the next close, at no more than 20% of the day's volume. Square-root market impact applies. Unfilled size carries over while the order is valid.
- **Every charge.** Brokerage, STT, stamp duty, exchange and SEBI fees and GST are charged on each fill. TER accrues daily and is paid monthly.
- **NAV like a fund office strikes it.** Trades settle on T+1. Dividends and coupons accrue and are received. Futures are marked to market daily. Payables and receivables appear in the NAV build-up.
- **Investment limits.** A rule pack for Flexi Cap ships with the platform: minimum 65% equity, single company and sector, gross exposure and hedge cover, covered calls, overseas headroom, debt issuer limits by rating, group and sector, unrated debt, REIT and InvIT caps, and AMC-wide ownership of a company. House rules on liquidity come with it.
  - A breach of a hard limit blocks the order.
  - A breach of a soft limit needs a written reason. Compliance sees every one.
  - A breach caused by market moves opens a cure clock.
- **Liquidity.** A four-day settlement ladder, the AMFI-style redemption stress test, and corporate actions.

## What leadership gets

- A leaderboard against the real fund or the index, ranked by return, excess return, information ratio or Sharpe. Excess return comes with a 90% range from a block bootstrap and a plain verdict (clearly ahead, clearly behind, too close to call), so luck is not mistaken for skill.
- A place to record the hiring decision. Leadership records a call on each manager (hire, shortlist, watch or not now) with the reason. Calls are kept with their history, sealed in the audit trail, never shown to the manager, and carried into the board report.
- A one-page board report that prints to A4 or saves as PDF.
- Risk and return for every portfolio: volatility, Sharpe, Sortino, maximum drawdown, tracking error, information ratio, beta, alpha and active share against the real fund.
- Brinson-Fachler attribution against the real fund, linked over the period. It splits the result into allocation, selection, costs and timing.
- Decision quality. Did higher-conviction calls do better? How often did each person beat the benchmark from the day of the decision? How often did they override a house limit?
- A compliance queue. Every house-limit override and breach gets a signed decision: accepted, action required (the fund manager is told what to fix) or escalated.
- AI summaries of a manager's reasoning, if you switch them on. Pick a manager and get a short read of how they decide, what has worked, how disciplined their exits and overrides are, and questions for the next review, written from their decision journal. Use Anthropic, OpenAI, Azure OpenAI, Google Gemini, or a model you host yourself (any OpenAI-compatible server such as Ollama or vLLM), so journals need never leave your network.
- A tamper-evident record. The audit log and every decision journal are append-only and hash-chained, and each audit record seals who, what and when. They can be verified in the app or independently from an export.

## Who sees what

| Role | Sees |
|---|---|
| Participant | Their own portfolio, the real fund's asset mix (or holdings, if the programme allows), and nobody else's portfolio or name |
| Reviewer (leadership) | Every portfolio and the leaderboard. Results can be live, as of the last month end, or only at the end |
| Compliance | Everything, plus the compliance queue where they record decisions, and the audit trail |
| Programme admin | People, roles and programmes, from the Administration view; never results |
| Platform operator | The Operations view: batch runs and data freshness, plus the audit trail |

These rules are enforced in the database with PostgreSQL row-level security, not only in the web app.

## Security

- Every secret (database passwords, the sign-in key, AI provider keys, the Keycloak admin password) lives in a bundled [OpenBao](https://openbao.org) vault, generated on the first start. Nothing secret sits in `.env`, an image, the database or a log.
- The audit log, decision journals and fills are append-only and hash-chained.
- Containers run read-only, as non-root users, with no Linux capabilities.
- Sign-in is OpenID Connect with PKCE against your own identity provider.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Try it

You need Docker with Compose.

```sh
cd deploy
cp .env.example .env        # settings only: every secret is generated into the bundled vault
docker compose --profile demo up -d --build
```

Open http://localhost:8080 and sign in as any demo person. The fund managers are P-01 to P-12, and the leadership, compliance and admin users are listed separately. The first start downloads the public market files and replays the programme, which takes several minutes.

For real use with single sign-on, a live market data feed and your own scheme, follow the [setup guide](docs/setup.md). To learn the product screen by screen, read the [user guide](docs/user-guide.md).

## Documentation

- [User guide](docs/user-guide.md): every role and screen, with screenshots, and how scoring, data and security work.
- [Setup guide](docs/setup.md): from the demo to a production install, step by step: sign-in and two-factor, secrets, AI keys, moving from demo to live, people and roles, backups, upgrades and troubleshooting.
- [Deployment](docs/deployment.md): Docker Compose, single sign-on, security settings, backups.
- [Running a programme](docs/running-a-programme.md): from loading a scheme to the final review.
- [Market and fund data](docs/data.md): data sources, file layouts and what free data does not cover.
- [How the simulation works](docs/how-it-works.md): the daily cycle, costs, flows, analytics, and the known limits.
- [Development](CONTRIBUTING.md), [Code of conduct](CODE_OF_CONDUCT.md), [Security policy](SECURITY.md), [Changelog](CHANGELOG.md).

## Stack

- API and engine: Python 3.12+, FastAPI, SQLAlchemy and PostgreSQL. Money uses decimal arithmetic throughout.
- Web app: React, TypeScript and ECharts.
- Sign-in: OIDC with PKCE. It works with Keycloak (bundled, with two-factor sign-in required), Entra ID, Okta and others. Demo sign-in must be switched on explicitly, shows a banner while on, and is refused in production.
- Tests: over 170 backend tests, including row-level security, the hash chains, compliance decisions and the full API, plus front-end tests. CI runs ruff, mypy (strict), pytest against PostgreSQL, the web build, and CodeQL.

## Status

Version 0.3 (see the [changelog](CHANGELOG.md)). The NSE end-of-day and AMFI NAV adapters have been run against the live files (December 2026: 3,462 equities, about 30,000 derivative contracts and 169 index closes from NSE; 14,540 schemes from AMFI), but not yet in a production programme. Total-return index levels, registrar flows, debt valuations and the instrument master still come from the AMC's own sources (see [data.md](docs/data.md)). Review the rule pack with your compliance team before a live programme.

Not affiliated with SEBI, AMFI, NSE, BSE or any asset management company. Licensed under [Apache 2.0](LICENSE).

**Disclaimer.** Shadow Portfolio is an independent project. It is not affiliated with, endorsed by or sponsored by PPFAS Asset Management or Parag Parikh Mutual Fund. The demo uses Parag Parikh Flexi Cap Fund only as an example, built from its public disclosures and AMFI NAVs. Nothing here is investment advice or a recommendation to buy or sell any security or fund. Past performance, real or simulated, does not indicate future results. See [NOTICE](NOTICE).
