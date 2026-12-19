#!/bin/sh
# First start only: create the two roles the platform uses and its database.
#  - shadowpf_owner owns the schema; migrations and the daily batch connect as it.
#  - shadowpf_app is what the API connects as. It owns nothing, so row-level security always applies.
# Passwords come from files the vault job writes (*_FILE), or from the environment without it.
set -eu
from_file() { eval "f=\${$1_FILE:-}"; if [ -n "$f" ]; then eval "$1=\$(cat \"\$f\")"; fi; }
from_file SHADOWPF_OWNER_PASSWORD
from_file SHADOWPF_APP_PASSWORD
: "${SHADOWPF_OWNER_PASSWORD:?set SHADOWPF_OWNER_PASSWORD or SHADOWPF_OWNER_PASSWORD_FILE}"
: "${SHADOWPF_APP_PASSWORD:?set SHADOWPF_APP_PASSWORD or SHADOWPF_APP_PASSWORD_FILE}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_pw="$SHADOWPF_OWNER_PASSWORD" -v app_pw="$SHADOWPF_APP_PASSWORD" <<'SQL'
CREATE ROLE shadowpf_owner LOGIN PASSWORD :'owner_pw';
CREATE ROLE shadowpf_app LOGIN PASSWORD :'app_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE shadowpf OWNER shadowpf_owner;
REVOKE ALL ON DATABASE shadowpf FROM PUBLIC;
GRANT CONNECT ON DATABASE shadowpf TO shadowpf_app;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname shadowpf -c "REVOKE CREATE ON SCHEMA public FROM PUBLIC; ALTER SCHEMA public OWNER TO shadowpf_owner;"
