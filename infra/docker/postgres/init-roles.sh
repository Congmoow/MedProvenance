#!/bin/sh
set -eu

# Align with docs/contracts/greenfield-baseline.sql and D-087 least-privilege model:
# - mvm_owner (POSTGRES_USER) owns schema mvm and runs SQL/DDL migrations.
# - mvm_runtime is a NOLOGIN group role receiving exact DML grants from greenfield-baseline.sql.
# - mvm_app (MVM_POSTGRES_APP_USER) is the non-superuser LOGIN role granted membership in mvm_runtime.
# - mvm_temporal (MVM_TEMPORAL_POSTGRES_USER) is an isolated non-superuser LOGIN role owning ONLY
#   dedicated `temporal` and `temporal_visibility` databases (zero access to business DB `mvm`).
APP_USER="${MVM_POSTGRES_APP_USER:-mvm_app}"
APP_PASS="${MVM_POSTGRES_APP_PASSWORD:-CHANGE_ME_DEV_RUNTIME}"
TEMPORAL_USER="${MVM_TEMPORAL_POSTGRES_USER:-mvm_temporal}"
TEMPORAL_PASS="${MVM_TEMPORAL_POSTGRES_PASSWORD:-CHANGE_ME_DEV_TEMPORAL}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mvm_runtime') THEN
      CREATE ROLE mvm_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${APP_USER}') THEN
      EXECUTE format(
        'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS INHERIT',
        '${APP_USER}',
        '${APP_PASS}'
      );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${TEMPORAL_USER}') THEN
      EXECUTE format(
        'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
        '${TEMPORAL_USER}',
        '${TEMPORAL_PASS}'
      );
    END IF;
  END
  \$\$;
  GRANT mvm_runtime TO "${APP_USER}";
  GRANT CONNECT ON DATABASE "${POSTGRES_DB}" TO "${APP_USER}";
  ALTER ROLE "${APP_USER}" SET search_path = mvm, public;
  REVOKE CONNECT ON DATABASE "${POSTGRES_DB}" FROM "${TEMPORAL_USER}";

  SELECT format('CREATE DATABASE %I OWNER %I', 'temporal', '${TEMPORAL_USER}')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal')\gexec

  SELECT format('CREATE DATABASE %I OWNER %I', 'temporal_visibility', '${TEMPORAL_USER}')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal_visibility')\gexec
EOSQL
