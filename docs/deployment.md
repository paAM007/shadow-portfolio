# Deployment

Shadow Portfolio runs on one host with Docker Compose. That is enough for a pilot with a few dozen participants. Everything stays inside your network. The only outbound traffic is to the market data sources you configure and to your identity provider.

## What runs

| Service | Image | Purpose |
|---|---|---|
| `db` | postgres:17 | All data. Row-level security enforces who sees what. |
| `migrate` | shadowpf-api | Creates or upgrades the schema, then exits. |
| `api` | shadowpf-api | The REST API (`/api/v1`). It is not published on a host port; the web container proxies to it. |
| `worker` | shadowpf-api | Once a day, at `SHADOWPF_DAILY_AT` (IST), loads the day's market data and the real fund's NAV, then strikes every NAV. |
| `web` | shadowpf-web | The web app and a reverse proxy to the API, on `WEB_PORT` (default 8080). |
| `keycloak` | Keycloak 26 | Optional (`--profile sso`): a bundled identity provider for trials. |
| `demo-seed` | shadowpf-api | Optional (`--profile demo`): wipes the database and loads the demo on real NSE / AMFI data up to the last session (needs internet; downloads are cached in `deploy/cache`). |

The API connects to PostgreSQL as `shadowpf_app`, a role that owns nothing, so row-level security always applies. Migrations and the daily batch use `shadowpf_owner`. Both roles are created on the database's first start by `deploy/postgres/10-roles.sh`.

## Demo

```sh
cd deploy
cp .env.example .env
# Set POSTGRES_PASSWORD, SHADOWPF_OWNER_PASSWORD, SHADOWPF_APP_PASSWORD and SHADOWPF_DEV_SECRET,
# each to the output of: openssl rand -hex 32
docker compose --profile demo up -d --build
```

Demo sign-in (`SHADOWPF_AUTH_MODE=dev`) lists built-in users and needs no password. The API refuses to start in this mode when `SHADOWPF_ENVIRONMENT=production`.

## Single sign-on

The web app signs in with OpenID Connect, authorization code flow with PKCE, as a public client. The API accepts only asymmetric signatures, checks the issuer and the audience, and reads roles from a claim.

### With the bundled Keycloak (trial)

In `.env`, use the "Single sign-on with the bundled Keycloak" block and set `KEYCLOAK_ADMIN_PASSWORD`. Then run:

```sh
docker compose --profile sso up -d --build
```

The realm `shadowpf` is imported with the five roles and the `shadowpf-web` client.

1. Open http://localhost:8180, sign in as `admin` and create users.
2. Give each user one of the realm roles: `participant`, `admin`, `reviewer`, `compliance` or `operator`.
3. If you change `WEB_PORT`, update the client's redirect URI and web origin to match.

The first time someone signs in, the platform creates their user record and takes their roles from the token. Roles granted in the app by a programme admin are added to those.

### With your company's identity provider

Register a public client (SPA) with PKCE. Then set:

```
SHADOWPF_ENVIRONMENT=production
SHADOWPF_AUTH_MODE=oidc
SHADOWPF_OIDC_ISSUER=https://...            # exactly the "iss" in your access tokens
SHADOWPF_OIDC_AUDIENCE=shadowpf-api         # the "aud" your IdP puts in access tokens for this app
SHADOWPF_OIDC_CLIENT_ID=...                 # the SPA client id
OIDC_ORIGIN=https://login.example.com       # lets the browser reach the IdP under the page's CSP
```

Further settings:

- `SHADOWPF_OIDC_ROLES_CLAIM` is a dotted path to a list of role names in the access token. The default is `realm_access.roles`, which is Keycloak's. For Entra ID app roles use `roles`.
- `SHADOWPF_OIDC_ROLE_PREFIX` handles namespaced role names. For example, `shadowpf-` maps `shadowpf-reviewer` to `reviewer`.
- `SHADOWPF_OIDC_JWKS_URL` is only needed when the API cannot reach the issuer's discovery document under the public URL.

Set the redirect URI to `https://<your host>/auth/callback`.

## Security settings that ship on

- **Web:** a strict Content Security Policy with no inline scripts. Other settings are `frame-ancestors 'none'`, `nosniff`, no referrer, and a Permissions-Policy. Access tokens are kept in session storage and never in local storage. People are signed out after `SHADOWPF_IDLE_TIMEOUT_MINUTES` (15 by default) without activity, with a minute's warning.
- **House style:** `SHADOWPF_BRAND` sets the web app's colours and type so it feels familiar to the AMC using it: `ink` (navy, the default) or `evergreen` (green and gold, rounded type). Only colours and type change. The product name stays, and no AMC's logo or name is ever shown.
- **Rate limits:** nginx allows 20 API requests a second per address (bursts to 80) and 10 demo sign-ins a minute; beyond that it answers 429. Behind a load balancer, set `real_ip_header` and `set_real_ip_from` in `frontend/nginx.conf.template` so limits apply to the person, not the balancer.
- **Containers:**
  - read-only root filesystems
  - all capabilities dropped
  - `no-new-privileges`
  - non-root users
  - the API is not exposed on the host
- **API:** OpenAPI docs are disabled in production, CORS is closed by default, and every response carries a request id.
- **Database:** append-only triggers protect the audit log, journals, notes, fills and compliance decisions, and each chain is hash-linked. Each audit record seals who, what, when, from where and the details together, and the application's database role cannot backdate an entry. To verify the chains, run `docker compose run --rm api verify`, or use the Audit trail view.
- **Changes are recorded:** every sign-in, order, note, compliance decision, data load, NAV close, export and admin change is written to the audit log.

Put TLS in front of `web`, using your load balancer or a reverse proxy such as nginx or Traefik.

## Market data

The default adapter is `nse_eod`. It uses NSE's free end-of-day files and AMFI NAVs. The files adapter reads CSVs from the data folder, `deploy/data`, which is mounted read-only. A vendor plug-in can be added with a Python entry point. See [data.md](data.md).

NSE's files carry no total-return index, FX, overseas prices, bond valuations or usable corporate actions. Unless the AMC drops those into the data folder, the nightly load fills the gaps from free public sources: the total-return benchmark is derived from the price index and its published dividend yield, USD/INR is the ECB reference rate, overseas closes and corporate actions come from Yahoo Finance, and bonds are carried forward at their last yield. Each fallback is noted in the load report. Turn them off with `SHADOWPF_MARKET_DATA_OPTIONS={"public_supplements": "false"}`.

The load also catches up: run without a date, it starts from the first day any active scheme is missing its NAV (at most ten days back), so a NAV published after the batch is picked up the next evening.

Changing to a licensed real-time or end-of-day feed is a configuration change only: set `SHADOWPF_MARKET_DATA_ADAPTER` to the vendor plug-in. Nothing else changes.

## Monitoring

`GET /api/v1/ops/status` (operations, admin, compliance and leadership roles) reports `ok`, `warning` or `error` with the reasons: a failed or late batch, prices, NAVs or the benchmark not loaded for the last trading day, a programme behind the calendar, or a calendar about to run out. Point your monitoring at it, or watch the Operations view. The daily batch time is `SHADOWPF_DAILY_AT` (23:15 IST by default, after AMFI's NAVs are out).

To be told at once when a market data load or a daily close fails, set `SHADOWPF_ALERT_WEBHOOK_URL` to a Teams, Slack or Google Chat incoming webhook (https only). The message names the run, when it started and the error.

## Backups

Everything is in PostgreSQL. For example:

```sh
docker compose exec -T db pg_dump -U postgres -Fc shadowpf > shadowpf-$(date +%F).dump
```

Restore into a fresh database created by the same init script, with `pg_restore -U postgres -d shadowpf`. The hash chains let you confirm afterwards that nothing changed: run `shadowpf verify`.

## Upgrades

```sh
git pull
docker compose up -d --build   # migrate runs before api and worker start
```

## Behind a corporate TLS-inspecting proxy

Image builds fetch packages from PyPI and npm. If your proxy re-signs TLS, pass its CA as a build secret. The secret is used during the build and is not kept in the image:

```sh
docker build --secret id=extra_ca,src=/path/to/corp-ca.pem -t shadowpf-api:local backend
docker build --secret id=extra_ca,src=/path/to/corp-ca.pem -t shadowpf-web:local frontend
docker compose up -d --no-build
```
