#!/bin/sh
set -eu

# 与 docs/contracts/greenfield-baseline.sql 和 D-087 最小权限模型保持一致。
APP_USER="${MVM_POSTGRES_APP_USER:-mvm_app}"
APP_PASS="${MVM_POSTGRES_APP_PASSWORD:-CHANGE_ME_DEV_RUNTIME}"
TEMPORAL_USER="${MVM_TEMPORAL_POSTGRES_USER:-mvm_temporal}"
TEMPORAL_PASS="${MVM_TEMPORAL_POSTGRES_PASSWORD:-CHANGE_ME_DEV_TEMPORAL}"

# 通过 psql 变量传递角色名和密码。不要把它们直接插入 SQL 文本，
# 因为合法密码可能包含引号或反斜杠。
psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v postgres_db="$POSTGRES_DB" \
  -v postgres_user="$POSTGRES_USER" \
  -v app_user="$APP_USER" \
  -v app_pass="$APP_PASS" \
  -v temporal_user="$TEMPORAL_USER" \
  -v temporal_pass="$TEMPORAL_PASS" <<'EOSQL'
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mvm_runtime') THEN
    CREATE ROLE mvm_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
END
$$;

SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS INHERIT',
  :'app_user',
  :'app_pass'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')\gexec

SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
  :'temporal_user',
  :'temporal_pass'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'temporal_user')\gexec

SELECT format('GRANT mvm_runtime TO %I', :'app_user')\gexec
SELECT format('ALTER ROLE %I SET search_path = mvm, public', :'app_user')\gexec

REVOKE CONNECT ON DATABASE :"postgres_db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"postgres_db" TO :"postgres_user";
GRANT CONNECT ON DATABASE :"postgres_db" TO :"app_user";
REVOKE CONNECT ON DATABASE :"postgres_db" FROM :"temporal_user";

SELECT format('CREATE DATABASE %I OWNER %I', 'temporal', :'temporal_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal')\gexec

SELECT format('CREATE DATABASE %I OWNER %I', 'temporal_visibility', :'temporal_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal_visibility')\gexec
EOSQL

for database_name in temporal temporal_visibility; do
  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$database_name" \
    -v database_name="$database_name" \
    -v temporal_user="$TEMPORAL_USER" <<'EOSQL'
REVOKE CONNECT ON DATABASE :"database_name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database_name" TO :"temporal_user";
EOSQL
done
