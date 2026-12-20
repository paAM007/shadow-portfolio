# Deployment

Shadow Portfolio runs on one host with Docker Compose. That is enough for a pilot with a few dozen participants. Everything stays inside your network. The only outbound traffic is to the market data sources you configure and to your identity provider.

## What runs

| Service | Image | Purpose |
|---|---|---|
| `vault` | OpenBao 2.7 | Holds every secret: database passwords, the sign-in key, the AI key, the Keycloak admin password. Not published on a host port. |
| `vault-init` | OpenBao 2.7 | Initialises and unseals the vault, generates the secrets on the first start, gives each service only what it needs, and unseals the vault again if it restarts. |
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
cp .env.example .env            # settings only: there are no secrets to fill in
docker compose --profile demo up -d --build
```

The first start generates every secret into the vault. See [Secrets](#secrets).

Demo sign-in (`SHADOWPF_AUTH_MODE=dev`) lists built-in users and needs no password, so anyone who can reach the app can sign in as anyone. It has to be asked for twice: the API starts in this mode only with `SHADOWPF_DEMO=true` as well, and it refuses to start in this mode at all when `SHADOWPF_ENVIRONMENT=production`. While it is on, every page shows a "Demo mode" banner. Use it only with made-up data.

## Single sign-on

The web app signs in with OpenID Connect, authorization code flow with PKCE, as a public client. The API accepts only asymmetric signatures, checks the issuer and the audience, and reads roles from a claim.

### With the bundled Keycloak (trial)

In `.env`, use the "Single sign-on with the bundled Keycloak" block. Then run:

```sh
docker compose --profile sso up -d --build
```

The realm `shadowpf` is imported with the five roles and the `shadowpf-web` client.

1. Open http://localhost:8180 and sign in as `admin`. The password was generated into the vault; read it with
   `docker compose exec vault-init sh -c 'BAO_ADDR=http://vault:8200 BAO_TOKEN=$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /keys/init/init.json) bao kv get -field=keycloak_admin_password -mount=secret shadowpf/bootstrap'`.
   Then create users.
2. Two-factor sign-in is required. Each new user sets up an authenticator app (such as Google Authenticator, Microsoft Authenticator or 1Password) at their first sign-in, and is asked for its code every time after that. To reset a lost phone, delete the user's OTP credential under **Users → Credentials**; they set it up again at the next sign-in. Your own identity provider (Entra ID, Okta) applies its own MFA policy instead.
3. Give each user one of the realm roles: `participant`, `admin`, `reviewer`, `compliance` or `operator`.
4. If you change `WEB_PORT`, update the client's redirect URI and web origin to match.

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

## Secrets

Nothing secret is kept in `.env`, in an image, in the repository or in a log. Every secret lives in the bundled [OpenBao](https://openbao.org) vault, the open-source fork of HashiCorp Vault:

| Secret | Where in the vault | Who can read it |
|---|---|---|
| Database passwords (`postgres`, `shadowpf_owner`, `shadowpf_app`) | `secret/shadowpf/bootstrap`, and the connection strings in `secret/shadowpf/app` | PostgreSQL gets them as files on first start; the API and worker read the connection strings |
| Demo sign-in signing key (`dev_secret`) | `secret/shadowpf/app` | API, worker |
| Failure alert webhook (it carries a token) | `secret/shadowpf/app` | API, worker |
| AI provider, model, endpoint and key for reasoning summaries | `secret/shadowpf/ai` | API (read and replace), worker (read) |
| Keycloak admin password | `secret/shadowpf/bootstrap` | Keycloak, as a file |

How it fits together:

- On the first start, `vault-init` initialises the vault, turns on its audit log (`/openbao/logs/audit.log`), and generates every secret with 256 bits of randomness. Values that are still in an older `.env` are imported once instead, so an existing database keeps its passwords; delete them from `.env` afterwards.
- The API and the worker each sign in with their own AppRole and read only their own paths (`deploy/vault/api.hcl`, `deploy/vault/worker.hcl`). Their role id and secret id are files on a volume only that service mounts. A new secret id is issued on every start and the old ones are destroyed. Tokens last an hour.
- PostgreSQL and Keycloak cannot talk to the vault, so they get their passwords as read-only files (`POSTGRES_PASSWORD_FILE`, ...), never as environment variables.
- The AI provider and key are set by a programme admin in **Administration, AI summaries**. They go straight to the vault and are never stored in the database or logged. The key is never shown again: the screen shows only its last four characters. Every change is written to the audit log.
- The unseal key and the root token are kept in the `vault-keys` volume, which only `vault-init` mounts.

To change the alert webhook, or any other stored setting:

```sh
docker compose exec vault-init sh -c 'export BAO_ADDR=http://vault:8200 BAO_TOKEN=$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /keys/init/init.json); bao kv patch -mount=secret shadowpf/app alert_webhook_url=https://...'
docker compose restart api worker
```

### For production

The bundled set-up suits a single-host pilot. Before real use:

- **Auto-unseal with your KMS or HSM** instead of a stored unseal key: add a `seal "awskms"`, `"azurekeyvault"`, `"gcpckms"`, `"pkcs11"` or `"transit"` block to `deploy/vault/config.hcl`, and drop the unseal step from `vault-init`.
- **Revoke the root token** once set-up is done (`bao token revoke -self`), and give operators named accounts.
- **Turn on TLS** on the vault listener if the vault runs on another host.
- **Or use the vault you already have.** Point `SHADOWPF_VAULT_ADDR` at your company's Vault or OpenBao, create the two AppRoles with the policies above, and mount their role and secret ids at `/run/vault`.
- **Or use a cloud secrets manager** (AWS Secrets Manager, Azure Key Vault, Google Secret Manager) through Kubernetes or Docker secrets: leave `SHADOWPF_VAULT_ADDR` unset and mount one file per setting in the folder named by `SHADOWPF_SECRETS_DIR`, named after the setting (`database_url`, `database_owner_url`, `dev_secret`, `ai_api_key`, ...). The app reads the vault first, then those files, then the environment.
- Back up the `vault-data` volume together with the database, and keep the unseal key (or KMS access) somewhere else.

## Security settings that ship on

- **Web:** a strict Content Security Policy with no inline scripts. Other settings are `frame-ancestors 'none'`, `nosniff`, no referrer, and a Permissions-Policy. Access tokens are kept in session storage and never in local storage. People are signed out after `SHADOWPF_IDLE_TIMEOUT_MINUTES` (15 by default) without activity, with a minute's warning.
- **House style:** `SHADOWPF_BRAND` sets the web app's colours and type so it feels familiar to the AMC using it: `evergreen` (green and gold, rounded type, the default) or `ink` (navy). Only colours and type change. The product name stays, and no AMC's logo or name is ever shown.
- **Rate limits:** nginx allows 20 API requests a second per address (bursts to 80) and 10 demo sign-ins a minute; beyond that it answers 429. Behind a load balancer, set `real_ip_header` and `set_real_ip_from` in `frontend/nginx.conf.template` so limits apply to the person, not the balancer.
- **Containers:**
  - read-only root filesystems
  - all capabilities dropped
  - `no-new-privileges`
  - non-root users
  - the API is not exposed on the host
- **API:** OpenAPI docs are disabled in production, CORS is closed by default, and every response carries a request id.
- **Database:** append-only triggers protect the audit log, journals, notes, fills and compliance decisions, and each chain is hash-linked. Each audit record seals who, what, when, from where and the details together, and the application's database role cannot backdate an entry. To verify the chains, run `docker compose run --rm api verify`, or use the Audit trail view.
- **Secrets:** kept in the vault, never in `.env`, images or logs. See [Secrets](#secrets).
- **Changes are recorded:** every sign-in, order, note, compliance decision, data load, NAV close, export, AI summary request and admin change is written to the audit log.

## AI summaries of a manager's reasoning

Off until a programme admin sets up a provider in **Administration, AI summaries**. Then:

- A fund manager can ask for a summary of their own decision journal, on the Decision journal page.
- Leadership and compliance can pick any manager on the leaderboard and ask for a summary of that manager's reasoning: what they believe, how they decide, what has worked, how disciplined their exits and overrides are, and questions for the next review.

Any of these providers can write the summary. The admin picks one, the model, and pastes the key; **Test the connection** sends one short request to check them.

| Provider | What to enter |
|---|---|
| Anthropic (Claude) | API key. Model defaults to `claude-opus-5-5`; a refused request is retried on another Claude model automatically. |
| OpenAI | API key and model id. |
| Azure OpenAI | Resource address (`https://<resource>.openai.azure.com`), deployment name, API key; API version optional. |
| Google Gemini | API key and model id. |
| OpenAI-compatible endpoint | Base address (for example `http://ollama:11434/v1` or a vLLM server) and model name; key optional. Use this to keep journals inside your network with a model you host. |

The summary is written from the journal alone: theses, conviction, horizons, exit triggers, overrides, follow-up notes and how each decision has done against the index. Nothing else leaves the platform, and only the journal of a portfolio the person may already see. The journal is passed as data the model is told never to follow as instructions, and the answer is shown as plain text, never as HTML. Each request is written to the audit log, and each person may ask for 20 an hour (`SHADOWPF_AI_REQUESTS_PER_HOUR`). The programme office does not see results, so it cannot ask for summaries either.

Each summary is kept, append-only, so the next reader sees the latest one at once and asks for a new one only when the journal has moved on. Leadership and compliance see the latest summary of a manager, with who asked for it and when, but never one written from results past their own cut-off. A manager sees only the summaries they asked for, so they do not learn when leadership looked at them.

The provider, model, endpoint and key are kept together in the vault (`secret/shadowpf/ai`), never in the database. Without a vault, set `SHADOWPF_AI_PROVIDER`, `SHADOWPF_AI_MODEL`, `SHADOWPF_AI_BASE_URL` and the key as the secret file `ai_api_key`.

## Market data

The default adapter is `nse_eod`. It uses NSE's free end-of-day files and AMFI NAVs. The files adapter reads CSVs from the data folder, `deploy/data`, which is mounted read-only. A vendor plug-in can be added with a Python entry point. See [data.md](data.md).

NSE's files carry no total-return index, FX, overseas prices, bond valuations or usable corporate actions. Unless the AMC drops those into the data folder, the nightly load fills the gaps from free public sources: the total-return benchmark is derived from the price index and its published dividend yield, USD/INR is the ECB reference rate, overseas closes and corporate actions come from Yahoo Finance, and bonds are carried forward at their last yield. Each fallback is noted in the load report. Turn them off with `SHADOWPF_MARKET_DATA_OPTIONS={"public_supplements": "false"}`.

The load also catches up: run without a date, it starts from the first day any active scheme is missing its NAV (at most ten days back), so a NAV published after the batch is picked up the next evening.

Changing to a licensed real-time or end-of-day feed is a configuration change only: set `SHADOWPF_MARKET_DATA_ADAPTER` to the vendor plug-in. Nothing else changes.

## Monitoring

`GET /api/v1/ops/status` (operations, admin, compliance and leadership roles) reports `ok`, `warning` or `error` with the reasons: a failed or late batch, prices, NAVs or the benchmark not loaded for the last trading day, a programme behind the calendar, or a calendar about to run out. Point your monitoring at it, or watch the Operations view. The daily batch time is `SHADOWPF_DAILY_AT` (23:15 IST by default, after AMFI's NAVs are out).

To be told at once when a market data load or a daily close fails, store a Teams, Slack or Google Chat incoming webhook (https only) as `alert_webhook_url` in the vault (see [Secrets](#secrets)). The message names the run, when it started and the error.

## Backups

Everything is in PostgreSQL, and the secrets are in the `vault-data` volume (back it up too, and keep the unseal key elsewhere). For example:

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
