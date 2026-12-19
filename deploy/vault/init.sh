#!/bin/sh
# Sets up and unseals the bundled OpenBao, then keeps it unsealed. Safe to run on every start.
#
#  1. First start: initialise (one unseal key, kept in the vault-keys volume that only this job mounts),
#     turn on KV v2 and AppRole (the audit log is declared in config.hcl), and generate every secret the platform needs:
#     database passwords, the dev sign-in key, the Keycloak admin password. Values already in the
#     environment (an older .env) are imported once instead, so an existing database keeps working.
#  2. Every start: write a fresh AppRole secret id for the API and for the worker (older ones are
#     destroyed), and the database passwords as files for PostgreSQL. Nothing is printed.
#  3. Then watch: if the server restarts sealed, unseal it again.
set -eu
umask 077
export BAO_ADDR=http://vault:8200
KEYS=/keys/init
OUT=/out

say() { echo "vault-init: $*"; }
rand() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
status() { bao status -format=json 2>/dev/null || true; }
field() { sed -n "s/.*\"$1\": *\"\{0,1\}\([^\",]*\)\"\{0,1\}.*/\1/p" | head -n 1; }

i=0
until wget -q -O /dev/null "$BAO_ADDR/v1/sys/health?uninitcode=200&sealedcode=200&standbyok=true"; do
  i=$((i + 1)); [ "$i" -gt 60 ] && { say "OpenBao did not start"; exit 1; }; sleep 1
done

if [ "$(status | field initialized)" != "true" ]; then
  say "initialising"
  mkdir -p "$KEYS"
  bao operator init -key-shares=1 -key-threshold=1 -format=json > "$KEYS/init.json.tmp"
  mv "$KEYS/init.json.tmp" "$KEYS/init.json"
fi
[ -s "$KEYS/init.json" ] || { say "OpenBao is initialised but $KEYS/init.json is missing; unseal it by hand"; exit 1; }
UNSEAL=$(tr -d '\n ' < "$KEYS/init.json" | sed 's/.*"unseal_keys_b64":\["\([^"]*\)".*/\1/')
unseal() { [ "$(status | field sealed)" = "true" ] && bao operator unseal "$UNSEAL" > /dev/null && say "unsealed"; return 0; }
unseal

BAO_TOKEN=$(tr -d '\n ' < "$KEYS/init.json" | sed 's/.*"root_token":"\([^"]*\)".*/\1/')
export BAO_TOKEN

bao secrets list | grep -q '^secret/' || bao secrets enable -path=secret -version=2 kv > /dev/null
bao auth list | grep -q '^approle/' || bao auth enable approle > /dev/null
bao policy write shadowpf-api /policies/api.hcl > /dev/null
bao policy write shadowpf-worker /policies/worker.hcl > /dev/null
for r in api worker; do
  bao write auth/approle/role/shadowpf-$r token_policies=shadowpf-$r token_ttl=1h token_max_ttl=24h \
    secret_id_ttl=0 token_no_default_policy=false > /dev/null
done

# ---- secrets: generated once, or imported once from an older .env
if ! bao kv get -mount=secret shadowpf/bootstrap > /dev/null 2>&1; then
  say "generating secrets"
  bao kv put -mount=secret shadowpf/bootstrap \
    postgres_password="${POSTGRES_PASSWORD:-$(rand)}" \
    owner_password="${SHADOWPF_OWNER_PASSWORD:-$(rand)}" \
    app_password="${SHADOWPF_APP_PASSWORD:-$(rand)}" \
    keycloak_admin_password="${KEYCLOAK_ADMIN_PASSWORD:-$(rand)}" > /dev/null
fi
get() { bao kv get -mount=secret -field="$1" shadowpf/bootstrap; }
OWNER_PW=$(get owner_password)
APP_PW=$(get app_password)
if ! bao kv get -mount=secret shadowpf/app > /dev/null 2>&1; then
  bao kv put -mount=secret shadowpf/app \
    database_url="postgresql+psycopg://shadowpf_app:$APP_PW@db:5432/shadowpf" \
    database_owner_url="postgresql+psycopg://shadowpf_owner:$OWNER_PW@db:5432/shadowpf" \
    dev_secret="${SHADOWPF_DEV_SECRET:-$(rand)}" \
    alert_webhook_url="${SHADOWPF_ALERT_WEBHOOK_URL:-}" > /dev/null
fi

# ---- files for the containers that cannot talk to OpenBao themselves
put() { # put <dir> <name> <value> <uid>
  mkdir -p "$OUT/$1"; printf '%s' "$3" > "$OUT/$1/$2.tmp"; chown "$4" "$OUT/$1/$2.tmp"; chmod 0400 "$OUT/$1/$2.tmp"
  mv "$OUT/$1/$2.tmp" "$OUT/$1/$2"
}
put db postgres_password "$(get postgres_password)" 70
put db owner_password "$OWNER_PW" 70
put db app_password "$APP_PW" 70
put keycloak admin_password "$(get keycloak_admin_password)" 1000
for r in api worker; do
  role="auth/approle/role/shadowpf-$r"
  for a in $(bao list -format=json "$role/secret-id" 2>/dev/null | tr -d '[]{}", ' | tr '\n' ' '); do
    bao write "$role/secret-id-accessor/destroy" secret_id_accessor="$a" > /dev/null
  done
  put "$r" role_id "$(bao read -field=role_id "$role/role-id")" 10001
  put "$r" secret_id "$(bao write -f -field=secret_id "$role/secret-id")" 10001
done
unset BAO_TOKEN UNSEAL_DONE
touch /tmp/ready
say "ready"

# ---- keep it unsealed
while sleep 15; do unseal || true; done
