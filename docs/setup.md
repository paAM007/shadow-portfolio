# Setup guide

This guide takes you from nothing to a running Shadow Portfolio, first as a demo on your own computer and then as a real installation for a fund house. Each step says what to run and how to check it worked, so a person, an IT team or an AI coding agent can follow it in order.

For what the product does, read the [user guide](user-guide.md). For deeper reference: [deployment.md](deployment.md) (services, secrets, security settings), [running-a-programme.md](running-a-programme.md) (loading a scheme and starting a programme) and [data.md](data.md) (data sources and file layouts).

**Contents:** [1. What you need](#1-what-you-need) · [2. Try the demo](#2-try-the-demo) · [3. How the pieces fit](#3-how-the-pieces-fit) · [4. Settings](#4-settings) · [5. Production install](#5-production-install) · [6. Secrets and the vault](#6-secrets-and-the-vault) · [7. Sign-in and two-factor](#7-sign-in-and-two-factor) · [8. Moving from demo to live](#8-moving-from-demo-to-live) · [9. People, roles and managers](#9-people-roles-and-managers) · [10. AI summaries and API keys](#10-ai-summaries-and-api-keys) · [11. Market data](#11-market-data) · [12. Day-to-day running](#12-day-to-day-running) · [13. Backups and restore](#13-backups-and-restore) · [14. Upgrades](#14-upgrades) · [15. Troubleshooting](#15-troubleshooting) · [16. Checklist for agents](#16-checklist-for-agents)

## 1. What you need

- **Docker** with **Docker Compose v2** (`docker compose version` should print a version). On Windows and macOS, Docker Desktop includes both. On Linux, install Docker Engine and the Compose plugin.
- **Git**, to fetch the code.
- **Internet access** from the host to NSE (`nsearchives.nseindia.com`) and AMFI (`www.amfiindia.com`) for live market data, plus PyPI and npm while images build. An offline demo is possible (see below).
- **A host:** any machine that runs Docker comfortably is enough for the demo. For a pilot, a small Linux server or VM is enough for a few dozen fund managers; give it room for the PostgreSQL data, the vault and the downloaded market files (the demo's cache alone is about 300 MB).
- **For production:** a DNS name, a TLS certificate and a reverse proxy or load balancer in front of the app, and an identity provider (Microsoft Entra ID, Okta, Keycloak or any OpenID Connect provider).

## 2. Try the demo

The demo loads twelve fictional fund managers running a paper copy of Parag Parikh Flexi Cap Fund on real NSE and AMFI data, plus leadership, compliance, operations and programme office users.

```sh
git clone https://github.com/paAM007/shadow-portfolio.git
cd shadow-portfolio/deploy
cp .env.example .env
docker compose --profile demo up -d --build
```

On Windows PowerShell, use `Copy-Item .env.example .env` instead of `cp`.

The first start builds the images, generates every secret into the vault, downloads the public market files and replays the programme to the latest trading day. Expect several minutes the first time; later rebuilds reuse the downloads in `deploy/cache`.

**Check it worked:**

```sh
docker compose ps                 # vault, db, api, worker and web should be running; migrate and demo-seed exit 0
docker compose logs -f demo-seed  # wait until it finishes
```

Open http://localhost:8080 and pick anyone to sign in as. Every page shows a **Demo mode** banner, because anyone can sign in as anyone without a password. Use made-up data only.

| Want to | Do this |
|---|---|
| Run with no internet | In `.env`, set `SHADOWPF_MARKET_DATA_ADAPTER=files` and `SHADOWPF_DEMO_DATA=sample` before the first start. The market is then synthetic. |
| Use another port | Set `WEB_PORT=8090` in `.env` and run `docker compose up -d` again. |
| Reload the demo from scratch | `docker compose --profile demo up -d --force-recreate demo-seed` (it wipes the database first). |
| Stop it | `docker compose --profile demo down` (keeps the data). |
| Remove it completely | `docker compose --profile demo down -v` (deletes the database and the vault). |

> **Never run the `demo` profile on a real installation.** The `demo-seed` service wipes the database every time it runs.

## 3. How the pieces fit

| Service | What it does |
|---|---|
| `vault` and `vault-init` | OpenBao vault. Generates and holds every secret; gives each service only what it needs. |
| `db` | PostgreSQL. All data, with row-level security deciding who sees what. |
| `migrate` | Creates or upgrades the database schema, then exits. |
| `api` | The REST API. Not published on a host port; reached through `web`. |
| `worker` | Every evening at `SHADOWPF_DAILY_AT` (IST), loads market data and runs the day for every programme. |
| `web` | The web app, and a proxy to the API, on `WEB_PORT` (HTTP). |
| `keycloak` | Optional (`--profile sso`): a bundled identity provider for trials. |
| `demo-seed` | Optional (`--profile demo`): wipes the database and loads the demo. |

Settings live in `deploy/.env`. Secrets never do: they live in the vault. Your own data files (instrument master, scheme file, registrar flows, vendor prices) go in `deploy/data`, which the containers see read-only as `/data`.

## 4. Settings

All settings are in `deploy/.env` (start from `.env.example`). The ones you are most likely to change:

| Setting | Default | Meaning |
|---|---|---|
| `SHADOWPF_ENVIRONMENT` | `production` | `production` refuses demo sign-in and a localhost identity provider. Use `development` only for the demo or a trial. |
| `SHADOWPF_AUTH_MODE` | `oidc` | `oidc` for single sign-on. `dev` is demo sign-in and also needs `SHADOWPF_DEMO=true`. |
| `SHADOWPF_DEMO` | `false` | Must be `true` for demo sign-in. Never in production. |
| `SHADOWPF_OIDC_ISSUER` | bundled Keycloak | Your identity provider's issuer, exactly as in the token's `iss`. |
| `SHADOWPF_OIDC_AUDIENCE` | `shadowpf-api` | The `aud` your provider puts in access tokens for this app. |
| `SHADOWPF_OIDC_CLIENT_ID` | `shadowpf-web` | The single-page app client id. |
| `SHADOWPF_OIDC_ROLES_CLAIM` | `realm_access.roles` | Where roles are in the token. Entra ID app roles: `roles`. |
| `SHADOWPF_OIDC_ROLE_PREFIX` | empty | For namespaced role names, such as `shadowpf-`. |
| `OIDC_ORIGIN` | empty | Your provider's origin, so the browser may reach it. |
| `SHADOWPF_MARKET_DATA_ADAPTER` | `nse_eod` | `nse_eod` (free NSE and AMFI files), `files` (only `deploy/data`) or a vendor plug-in name. |
| `SHADOWPF_DAILY_AT` | `23:15` | When the evening run starts, IST. |
| `SHADOWPF_REVIEW_SLA_DAYS` | `5` | Days before an undecided compliance item is marked late. |
| `SHADOWPF_IDLE_TIMEOUT_MINUTES` | `15` | Sign out after this long without activity. |
| `SHADOWPF_BRAND` | `evergreen` | Look of the web app: `evergreen` (green and gold) or `ink` (navy). |
| `SHADOWPF_AI_REQUESTS_PER_HOUR` | `20` | AI summaries each person may ask for in an hour. |
| `WEB_PORT` | `8080` | Port the web app listens on. |

After changing `.env`, apply it with `docker compose up -d` (add `--profile sso` if you use the bundled Keycloak).

## 5. Production install

1. **Prepare the host.** Install Docker and Git, then clone the repository:
   ```sh
   git clone https://github.com/paAM007/shadow-portfolio.git
   cd shadow-portfolio/deploy
   cp .env.example .env
   ```
2. **Edit `.env`.** Comment out the demo block (`SHADOWPF_AUTH_MODE=dev` and `SHADOWPF_DEMO=true`) and fill in the block for your identity provider (see [section 7](#7-sign-in-and-two-factor)). Set `SHADOWPF_ENVIRONMENT=production`.
3. **Put TLS in front.** The `web` container speaks plain HTTP on `WEB_PORT`. Publish it only to your reverse proxy or load balancer, which terminates HTTPS for your DNS name (for example `https://shadowpf.yourfund.in`). Behind a load balancer, set `real_ip_header` and `set_real_ip_from` in `frontend/nginx.conf.template` so rate limits apply per person.
4. **Start it, without the demo profile:**
   ```sh
   docker compose up -d --build
   ```
5. **Check it:**
   ```sh
   docker compose ps                         # all services up; migrate exited 0
   curl -s http://localhost:8080/healthz     # the API answers through the web container
   curl -s http://localhost:8080/api/v1/config
   ```
   `/api/v1/config` should show `"auth_mode":"oidc"` and `"environment":"production"`. Opening the site should send you to your identity provider's sign-in page, with no Demo mode banner.
6. **Harden the vault** for production (see [section 6](#6-secrets-and-the-vault)).
7. **Make yourself programme admin** and set up the first programme ([section 9](#9-people-roles-and-managers) and [running-a-programme.md](running-a-programme.md)).

## 6. Secrets and the vault

Nothing secret goes in `.env`, an image, the repository, the database or a log. On the first start, `vault-init` generates every secret with 256 bits of randomness into the bundled OpenBao vault:

- database passwords
- the demo sign-in key
- the Keycloak admin password
- the failure alert webhook, if you set one
- the AI provider, model and key, once a programme admin sets them

The API and the worker each read only their own secrets, with their own vault identity.

**Read a secret** (for example the bundled Keycloak's admin password):

```sh
docker compose exec vault-init sh -c 'BAO_ADDR=http://vault:8200 BAO_TOKEN=$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /keys/init/init.json) bao kv get -field=keycloak_admin_password -mount=secret shadowpf/bootstrap'
```

**Set the failure alert webhook** (Teams, Slack or Google Chat, https only):

```sh
docker compose exec vault-init sh -c 'export BAO_ADDR=http://vault:8200 BAO_TOKEN=$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /keys/init/init.json); bao kv patch -mount=secret shadowpf/app alert_webhook_url=https://...'
docker compose restart api worker
```

**Before real use:**

- Use auto-unseal with your KMS or HSM instead of the stored unseal key (a `seal` block in `deploy/vault/config.hcl`).
- Revoke the root token once setup is done, and give operators named accounts.
- Or point the app at your company's existing Vault or OpenBao (`SHADOWPF_VAULT_ADDR`), or at a cloud secrets manager through mounted secret files (`SHADOWPF_SECRETS_DIR`).
- Back up the `vault-data` volume with the database, and keep the unseal key (or KMS access) somewhere else.

Details: [deployment.md, Secrets](deployment.md#secrets).

## 7. Sign-in and two-factor

Shadow Portfolio signs people in with OpenID Connect (authorization code flow with PKCE). Use the bundled Keycloak for a trial, or your own identity provider for real use.

### Option A: the bundled Keycloak (trial)

1. In `.env`, use the "Single sign-on with the bundled Keycloak" block:
   ```
   SHADOWPF_ENVIRONMENT=development
   SHADOWPF_AUTH_MODE=oidc
   SHADOWPF_OIDC_ISSUER=http://localhost:8180/realms/shadowpf
   SHADOWPF_OIDC_JWKS_URL=http://keycloak:8080/realms/shadowpf/protocol/openid-connect/certs
   OIDC_ORIGIN=http://localhost:8180
   ```
2. Start it: `docker compose --profile sso up -d --build`.
3. Open http://localhost:8180, sign in as `admin` with the password from the vault ([section 6](#6-secrets-and-the-vault)), switch to the `shadowpf` realm, and create users under **Users**. Set a password for each under **Credentials**.
4. Give each user a realm role under **Role mapping**: `participant`, `reviewer`, `compliance`, `operator` or `admin`.
5. **Two-factor is required.** At their first sign-in, each user scans a QR code with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password and others), and enters a code every time after that. To reset a lost phone, delete the user's OTP credential under **Users → Credentials**; they set it up again at their next sign-in.

The bundled Keycloak runs in development mode on `localhost`. It is meant for trials. For production, use your company's provider, or run Keycloak in production mode with its own hostname, TLS and database.

### Option B: your company's identity provider

1. **Register an app** in your provider as a public single-page app with PKCE. Set the redirect URI to `https://<your host>/auth/callback` and allow `https://<your host>` as a web origin.
2. **Create five roles** (or groups exposed as roles): `participant`, `reviewer`, `compliance`, `operator`, `admin`. Namespaced names such as `shadowpf-reviewer` work with `SHADOWPF_OIDC_ROLE_PREFIX=shadowpf-`.
3. **Make sure access tokens carry** the issuer, an audience the API accepts, and the roles.
4. **Set `.env`:**
   ```
   SHADOWPF_ENVIRONMENT=production
   SHADOWPF_AUTH_MODE=oidc
   SHADOWPF_OIDC_ISSUER=https://...           # exactly the "iss" in your access tokens
   SHADOWPF_OIDC_AUDIENCE=shadowpf-api        # the "aud" in access tokens for this app
   SHADOWPF_OIDC_CLIENT_ID=...                # the app's client id
   SHADOWPF_OIDC_ROLES_CLAIM=roles            # for Entra ID app roles; Keycloak: realm_access.roles
   OIDC_ORIGIN=https://login.example.com      # your provider's origin
   ```
5. **Require two-factor** with your provider's own MFA or conditional access policy.
6. Apply with `docker compose up -d`, then sign in.

Roles can come from the token, from the app (granted by a programme admin), or both; the app adds them together.

## 8. Moving from demo to live

The demo database holds fictional people and a fictional programme, and demo sign-in lets anyone in. Start a real installation clean:

1. **Remove the demo,** including its database and vault:
   ```sh
   docker compose --profile demo down -v
   ```
   To keep the downloaded market files, leave `deploy/cache` as it is.
2. **Edit `.env`:** remove or comment out `SHADOWPF_AUTH_MODE=dev` and `SHADOWPF_DEMO=true`, set `SHADOWPF_ENVIRONMENT=production` (or `development` for a Keycloak trial), and fill in sign-in as in [section 7](#7-sign-in-and-two-factor). Remove `SHADOWPF_DEMO_DATA`.
3. **Start without the demo profile:** `docker compose up -d --build` (add `--profile sso` for the bundled Keycloak). New secrets are generated into a fresh vault.
4. **Check:** no Demo mode banner, and the site sends you to your identity provider.
5. **Set up your programme** ([section 9](#9-people-roles-and-managers)).

If you leave demo sign-in on by mistake, the app protects you: it refuses to start with `SHADOWPF_AUTH_MODE=dev` unless `SHADOWPF_DEMO=true` is also set, and refuses it in production either way.

## 9. People, roles and managers

All commands run in the API container. In `deploy`:

```sh
alias sp='docker compose run --rm api'     # PowerShell: function sp { docker compose run --rm api @args }
```

1. **Make yourself programme admin.** Sign in once so your identity provider's subject (`sub`) is known, then:
   ```sh
   sp create-admin --subject "<your sub>" --name "Your Name" --email you@yourfund.in
   ```
   In Keycloak, the `sub` is the user's ID on their **Details** tab.
2. **Add people.** In the app, open **Administration → People and roles → Add person**. Enter their sign-on subject, name and work email, and give them roles:

   | Role in the app | Role name | For |
   |---|---|---|
   | Fund manager | `participant` | Each candidate |
   | Leadership | `reviewer` | CIO, investment committee |
   | Compliance | `compliance` | Compliance team |
   | Operations | `operator` | IT or fund operations |
   | Programme office | `admin` | Whoever sets up programmes |

   People who sign in before you add them appear in the list with no role; give them one there. Roles can also come from your identity provider.
3. **Load the scheme and its data:** instrument master, scheme file, the start date's market data and the real fund's latest portfolio disclosure. Follow [running-a-programme.md, steps 2 to 4](running-a-programme.md#2-load-the-instrument-master).
4. **Create the programme:** **Administration → Programmes → New programme.** Pick the scheme, the start and end dates (at least a year apart), how managers start (copy of the fund, or cash) and the visibility settings.
5. **Assign fund managers:** in the programme, add each fund manager with a short portfolio name (for example "Value contrarian"). They get codes P-01, P-02 and so on. Other managers only ever see codes.
6. **Start the programme:** **Start programme**. Day zero is created and the evening run takes over.

Everything here can also be scripted against the admin API; see [running-a-programme.md, step 5](running-a-programme.md#5-create-the-programme-and-add-participants).

## 10. AI summaries and API keys

AI summaries are off until a programme admin switches them on.

1. Sign in as a programme admin and open **Administration → AI summaries**.
2. Choose a provider and fill in:

   | Provider | What to enter |
   |---|---|
   | Anthropic (Claude) | API key. The model has a default. |
   | OpenAI | API key and model id. |
   | Azure OpenAI | Resource address (`https://<resource>.openai.azure.com`), deployment name, API key; API version optional. |
   | Google Gemini | API key and model id. |
   | OpenAI-compatible (self-hosted) | Base address, such as `http://ollama:11434/v1` or a vLLM server, and model name; key optional. Journals never leave your network. |

3. Choose **Test the connection**, then save.

The key goes straight into the vault. It is never stored in the database or logged, and afterwards only its last four characters are shown. Every change is recorded in the audit trail. To switch off, choose **Turn off and delete key** on the same page.

Without the bundled vault, set `SHADOWPF_AI_PROVIDER`, `SHADOWPF_AI_MODEL` and `SHADOWPF_AI_BASE_URL` as settings, and the key as a secret file named `ai_api_key` in `SHADOWPF_SECRETS_DIR`.

## 11. Market data

- **Free data (default):** `SHADOWPF_MARKET_DATA_ADAPTER=nse_eod` reads NSE's end-of-day files and AMFI NAVs. Gaps that free data does not cover (the benchmark's total-return index, FX, overseas prices, bond values, corporate actions) are filled from free public sources unless you supply files, and each fallback is noted in the run's report.
- **Your own files:** put the AMC's data in `deploy/data`: the registrar's daily flows in `real_fund.csv`, the total-return index in `indices.csv`, vendor bond prices in `prices/`, and so on. Files in this folder take precedence. Layouts are in [data.md](data.md).
- **Offline or air-gapped:** `SHADOWPF_MARKET_DATA_ADAPTER=files` reads only the data folder.
- **A licensed vendor feed:** install the vendor plug-in and set `SHADOWPF_MARKET_DATA_ADAPTER` to its name. Nothing else changes.

Before a programme starts, run the loaders on a few live days and check the Operations view.

## 12. Day-to-day running

- **The evening run** starts at `SHADOWPF_DAILY_AT` (23:15 IST by default). It loads the day's data and runs every pending day for every programme.
- **If data for a day is missing,** the run stops at that day and tries again the next evening. To catch up by hand:
  ```sh
  sp load-market --from 2027-04-01 --to 2027-04-05
  sp run-days
  ```
- **Market holidays:** `sp mark-holiday 2027-10-21`.
- **Trading calendar:** extend it before it runs out (the Operations view warns you): `sp extend-calendar --until 2028-03-31 --holidays /data/setup/holidays.txt`.
- **Monitoring:** watch the **Operations** view, or point your monitoring at `GET /api/v1/ops/status`, which returns `ok`, `warning` or `error` with reasons. Store an alert webhook to be told at once when a run fails ([section 6](#6-secrets-and-the-vault)).
- **Verify the records:** `sp verify` rechecks the audit trail and every journal. Compliance can do the same from the Audit trail view.

## 13. Backups and restore

Everything is in PostgreSQL, and the secrets are in the `vault-data` volume. Back up both, and keep the vault's unseal key (or KMS access) somewhere else.

```sh
docker compose exec -T db pg_dump -U postgres -Fc shadowpf > shadowpf-$(date +%F).dump
```

To restore, restore into a fresh database created the same way, with `pg_restore -U postgres -d shadowpf`. Afterwards, run `sp verify`: the hash chains confirm nothing changed.

## 14. Upgrades

```sh
cd shadow-portfolio
git pull
cd deploy
docker compose up -d --build      # migrations run before the API and worker start
```

Read the [changelog](../CHANGELOG.md) first: it lists any setting you need to add. Take a backup before upgrading.

## 15. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `api` restarts with "SHADOWPF_AUTH_MODE=dev signs anyone in without a password" | Demo sign-in without the demo flag. For the demo, add `SHADOWPF_DEMO=true` to `.env`. For real use, switch to `oidc`. |
| `api` restarts with "not allowed in production" | Demo sign-in or a localhost identity provider with `SHADOWPF_ENVIRONMENT=production`. Configure your real provider. |
| "Sign in required" or a sign-in loop | The issuer, audience or client id do not match the token. Compare `SHADOWPF_OIDC_ISSUER` with the token's `iss` exactly, including any trailing slash, and check the redirect URI is `https://<host>/auth/callback`. |
| Signed in, but "no role" or empty pages | The person has no role. Give them one in **Administration → People and roles**, or check `SHADOWPF_OIDC_ROLES_CLAIM` points at the roles in the token. |
| The browser cannot reach the sign-in page | `OIDC_ORIGIN` is not set to your provider's origin, so the page's security policy blocks it. |
| Port already in use | Set another `WEB_PORT` in `.env`. |
| Image builds fail behind a corporate proxy | Pass your proxy's CA as a build secret; see [deployment.md](deployment.md#behind-a-corporate-tls-inspecting-proxy). |
| The demo takes long to load the first time | It downloads about 300 MB of public files. Follow `docker compose logs -f demo-seed`. |
| Data is stale, or a banner says a run failed | Open the **Operations** view for the reason. Check internet access to NSE and AMFI, then catch up with `sp load-market` and `sp run-days`. |
| A programme is behind the calendar | A day's data is missing. Supply it, or `sp mark-holiday` if the exchange was closed. |
| AI summaries fail | Use **Test the connection** in Administration → AI summaries. Check the key, the model id and outbound access to the provider. |
| Want to see what went wrong | `docker compose logs api worker --tail 200` |

## 16. Checklist for agents

For an AI coding agent or a script, in order. Stop and report if any check fails.

1. `docker compose version` prints v2 or later; `git --version` works.
2. `git clone https://github.com/paAM007/shadow-portfolio.git && cd shadow-portfolio/deploy && cp .env.example .env`
3. **Demo:** `docker compose --profile demo up -d --build`; wait until `docker compose ps -a` shows `demo-seed` exited with code 0; `curl -s http://localhost:8080/api/v1/config` shows `"auth_mode":"dev"`.
4. **Production:** edit `.env` as in [section 5](#5-production-install) and [section 7](#7-sign-in-and-two-factor); never use `--profile demo`; `docker compose up -d --build`; `/api/v1/config` shows `"auth_mode":"oidc"` and `"environment":"production"`; `curl -s http://localhost:8080/healthz` answers.
5. Never write secrets into `.env`, the repository or logs. They belong in the vault ([section 6](#6-secrets-and-the-vault)).
6. `docker compose run --rm api verify` reports the audit trail and journals intact.
7. Leave creating people, giving roles and starting a programme to a person with the programme admin role, unless they ask you to script it.
