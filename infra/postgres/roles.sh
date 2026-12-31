#!/usr/bin/env bash
# Rolleri oluşturur veya parolalarını günceller. Her `make up` çalıştırır; tekrarı zararsızdır.
#   docflow_owner:      migration'ları çalıştırır, tabloların sahibidir.
#   docflow_app:        API ve worker; tablo sahibi değildir, RLS'i aşamaz.
#   docflow_auth:       giriş yapamaz; tenant bilinmeden yapılan kimlik aramalarının sahibidir (ADR-012).
#   docflow_dispatcher: outbox göndericisi; yalnızca outbox ve iş kilitlerini görür.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --quiet \
  -v owner="$DOCFLOW_OWNER_PASSWORD" -v app="$DOCFLOW_APP_PASSWORD" \
  -v dispatcher="$DOCFLOW_DISPATCHER_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['docflow_owner', 'docflow_app', 'docflow_dispatcher', 'docflow_auth']) r
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) \gexec
ALTER ROLE docflow_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'owner';
ALTER ROLE docflow_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'app';
ALTER ROLE docflow_dispatcher LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'dispatcher';
ALTER ROLE docflow_auth NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
-- Migration fonksiyonları bu role devredebilsin; yetkileri kendiliğinden miras almasın.
GRANT docflow_auth TO docflow_owner WITH INHERIT FALSE, SET TRUE;
REVOKE ALL ON DATABASE :"DBNAME" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"DBNAME" TO docflow_owner, docflow_app, docflow_dispatcher;
ALTER SCHEMA public OWNER TO docflow_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO docflow_app, docflow_dispatcher, docflow_auth;
SQL
