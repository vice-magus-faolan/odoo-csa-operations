#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

readonly verify_database="${VERIFY_TEST_DATABASE:-csa_cycle2_verify}"
readonly modules=(csa_core csa_sale csa_distribution csa_allocation csa_stock)
readonly addons_path="/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons"

require_database_identifier() {
  if [[ ! "$1" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
    printf 'VERIFY_TEST_DATABASE must be a lowercase PostgreSQL identifier of at most 63 characters: %s\n' "$1" >&2
    exit 1
  fi
}

compose_database_value() {
  local variable_name="$1" value
  value="$(docker compose exec --no-TTY db printenv "$variable_name")" || {
    printf 'Unable to read %s from the running database container.\n' "$variable_name" >&2
    return 1
  }
  test -n "$value" || {
    printf 'The running database container has an empty %s value.\n' "$variable_name" >&2
    return 1
  }
  printf '%s' "$value"
}

require_database_identifier "$verify_database"
git diff --check
python3 scripts/check_repo.py
python3 scripts/check_modules.py
docker compose config --quiet

postgres_user="$(compose_database_value POSTGRES_USER)"
postgres_database="$(compose_database_value POSTGRES_DB)"
database_exists_sql="SELECT 1 FROM pg_database WHERE datname = '${verify_database}'"
if docker compose exec --no-TTY db psql -U "$postgres_user" -d "$postgres_database" -tAc "$database_exists_sql" | tr -d '[:space:]' | grep -qx '1'; then
  printf 'Verification database %s already exists. Refusing to reuse it; choose a new VERIFY_TEST_DATABASE.\n' "$verify_database" >&2
  exit 1
fi

docker compose run --rm --no-deps odoo \
  --addons-path="$addons_path" --http-interface=127.0.0.1 \
  -d "$verify_database" --init "$(IFS=,; printf '%s' "${modules[*]}")" \
  --without-demo=True --stop-after-init --test-enable \
  --test-tags /csa_core,/csa_distribution,/csa_sale,/csa_allocation,/csa_stock

printf 'Canonical repository verification passed.\n'
