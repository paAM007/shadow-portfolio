# Running a programme

A programme (a "cohort" in the API) is one run of the platform. It covers one real scheme, a start date, an end date at least a year later, and the people leadership chose. This page walks through setting one up on a deployment that already exists (see [deployment.md](deployment.md)).

The commands below run inside the API container. Files you pass to them go in the data folder (`deploy/data`), which the containers see as `/data`:

```sh
cd deploy
alias sp='docker compose run --rm api'      # then: sp <command>
```

## 1. Make yourself a programme admin

Use the subject (`sub` claim) your identity provider gives you. In Keycloak it is the user's id.

```sh
sp create-admin --subject "<your sub>" --name "Your Name"
```

## 2. Load the instrument master

The master is your classification of every instrument the scheme might hold or trade: sector, market-cap category (AMFI list), issuer, group, rating, and the terms of bonds and derivatives. Exchange files do not carry these, and limits such as sector and group depend on them. See [examples/instruments.example.csv](examples/instruments.example.csv) for the columns, and [data.md](data.md) for the details.

```sh
sp load-instruments /data/setup/instruments.csv
```

Re-run it whenever classifications change, for example when AMFI publishes its half-yearly market-cap list.

## 3. Load the scheme

The scheme file names the plans and their TERs, the benchmark, the rule pack, how flows are mirrored, and the execution and liquidity settings. Start from [examples/scheme.flexi-cap.yaml](examples/scheme.flexi-cap.yaml).

```sh
sp load-scheme /data/setup/scheme.yaml
```

A copy of the rule pack is pinned in the database, so later edits to YAML files on disk cannot change the limits of a programme that is already running. To change the limits of a scheme in use, pass `--replace-rules`. The change is recorded in the audit log.

**Have your compliance team review the rule pack before the start.** The shipped pack cites the SEBI regulations and circulars each limit comes from, but your scheme information document and house rules may differ.

## 4. Load the start date's data

The programme starts from the real fund's state on the start date:

1. **Market data for the start date:**
   ```sh
   sp load-market --date 2027-04-01
   ```
2. **The real fund's numbers for the start date.** Add a row to `/data/real_fund.csv` with AUM, NAV per plan and the day's flows. The first row needs `aum`; after that, AUM rolls forward from flows and NAV.
3. **The latest portfolio disclosure on or before the start date.** This is only needed if participants start with a copy of the fund's holdings, which is the default. Weights are taken against `--aum` when you give it, so that cash counts:
   ```sh
   sp load-holdings example-flexi-cap 2027-03-31 /data/setup/holdings-2027-03.csv --aum 295000000000
   ```

## 5. Create the programme and add participants

Sign in as a programme admin and open **Administration**.

- **People and roles:** add each person with their identity provider's subject (the `sub` claim), name and work email, and give them roles: fund manager, leadership, compliance, operations or programme admin. People who sign in before you add them appear here with no role.
- **Programmes:** choose **New programme**, pick the scheme, the dates (at least a year apart) and the visibility settings, then add each fund manager with a short portfolio name. The programme stays a draft until you start it.

Admins see who is in a programme, never portfolios or results. Every change is recorded in the audit trail.

The same steps can be scripted against the admin API. With an access token for your admin user (`$T`):

```sh
API=https://shadowpf.example.com/api/v1

# The programme. start_mode "copy" starts everyone from the fund's holdings; "cash" starts from cash.
curl -sX POST $API/admin/cohorts -H "Authorization: Bearer $T" -H 'Content-Type: application/json' -d '{
  "scheme_id": "example-flexi-cap",
  "name": "Flexi Cap programme 2027-28",
  "start_date": "2027-04-01",
  "end_date": "2028-03-31",
  "start_mode": "copy",
  "real_fund_visibility": "mix",
  "reviewer_visibility": "live"
}'
```

- `real_fund_visibility` controls what participants see of the real fund: `none`, `mix` (asset-class mix, the default) or `holdings`.
- `reviewer_visibility` controls what leadership sees: `live`, `monthly` (as of the last month end) or `end` (only after the programme closes). Compliance always sees everything.

People appear as users the first time they sign in. You can also create them ahead of time:

```sh
curl -sX POST $API/admin/users -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
  -d '{"subject": "<their sub>", "name": "Their Name", "roles": ["participant"]}'

curl -sX POST $API/admin/cohorts/<cohort id>/participants -H "Authorization: Bearer $T" \
  -H 'Content-Type: application/json' -d '{"user_id": "<user id>", "display_name": "Value contrarian"}'
```

Participants get codes P-01, P-02 and so on. Other participants see only codes, never names.

Give leadership the `reviewer` role and the compliance team `compliance`. You can do this in your identity provider or with `POST /admin/users/{id}/roles`.

## 6. Start

Choose **Start programme** in Administration, or:

```sh
curl -sX POST $API/admin/cohorts/<cohort id>/start -H "Authorization: Bearer $T"
```

This creates day zero for every portfolio and for the real-fund baseline. From then on, the worker runs every evening:

1. It loads the day's prices, index levels and NAVs.
2. It runs every pending day in order. For each day it fills orders, applies flows, accrues TER, strikes NAVs and checks limits.

If data for a day is missing, the run stops at that day and resumes the next evening. To catch up by hand, run `sp load-market --from D1 --to D2` and then `sp run-days`. On a market holiday the exchange publishes nothing; record the holiday with `sp mark-holiday 2027-10-21`.

## During the programme

- Participants trade from the order ticket. Each order needs a thesis of at least 40 characters, a conviction from 1 to 5, a horizon and an exit trigger. Breaching a soft limit also needs a reason. Participants can add follow-up notes but cannot edit or delete anything.
- Leadership watches the Leadership view, subject to `reviewer_visibility`. The league table can be ranked by return, excess return, information ratio or Sharpe, and each manager carries a verdict from the 90% range: clearly ahead, clearly behind, or too close to call. **Board report** gives a one-page summary that prints to A4 or saves as PDF.
- Leadership records its call on each manager from the leaderboard: hire, shortlist, watch or not now, with a written reason. A new call supersedes the last and both are kept; each is signed and recorded in the audit trail. Calls are visible to leadership only (not to the manager, compliance, the programme office or operations) and appear in the board report under **Leadership's calls**.
- Compliance works through the **Compliance** queue. Every house-limit override and every limit breach needs a decision: accepted, action required (the fund manager sees the request at the top of their portfolio) or escalated (to the CIO or risk committee). Each decision needs a written reason, is signed with the reviewer's name, and is recorded in the audit trail. Decisions can be revisited; the history is kept. An item still waiting for a decision after `SHADOWPF_REVIEW_SLA_DAYS` days (5 by default) is marked late, and the count of late items heads the queue.
- Compliance can verify the audit log and every journal at any time, from the Audit trail view or with `sp verify`, filter it by person, portfolio, action and date, and export the chain to check it outside the platform. Sign-ins and exports of results or of the audit trail are recorded too.
- Operations watches the **Operations** view: each batch run, the latest date loaded for prices, NAVs and the benchmark, programmes that have fallen behind the calendar, and equities still without a sector. Staff see a banner across the app when data is stale or a run failed.

## At the end

Close the programme from Administration (or `PATCH /admin/cohorts/{id}` with `{"status": "closed"}`). Its settings become final. The leaderboard exports to CSV from the Leadership view. Results, journals and the audit trail stay available read-only.
