#!/usr/bin/env bash
# Yalnızca boş veri dizininde çalışır. Uygulama süper kullanıcıyla bağlanmaz.
#   docflow_owner: migration'ları çalıştırır, tabloların sahibidir.
#   docflow_app:   API ve worker; tablo sahibi değildir, RLS'i aşamaz.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v owner_password="$DOCFLOW_OWNER_PASSWORD" -v app_password="$DOCFLOW_APP_PASSWORD" -v db="$POSTGRES_DB" <<'SQL'
CREATE ROLE docflow_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'owner_password';
CREATE ROLE docflow_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'app_password';
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO docflow_owner, docflow_app;
ALTER SCHEMA public OWNER TO docflow_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO docflow_app;
SQL
