#!/bin/bash
# Runs once, only on a fresh (empty) postgres data volume — the official
# postgres image's docker-entrypoint-initdb.d convention. Creates a second
# database on the same Postgres server/instance for MLflow's backend store,
# kept separate from agentbase_dev so MLflow's tables never mix with the
# Alembic-managed app schema. If the pgdata volume already exists from
# before this file was added, run the CREATE DATABASE line manually once.
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    SELECT 'CREATE DATABASE mlflow'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mlflow')\gexec
EOSQL
