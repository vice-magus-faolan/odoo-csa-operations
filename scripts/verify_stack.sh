#!/usr/bin/env bash
# Start the isolated stack and prove each approved CSA add-on installs once.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

readonly verify_database="${VERIFY_DATABASE:-csa_cycle1_verify}"
readonly modules=(csa_core csa_sale csa_distribution csa_allocation csa_stock)
readonly addons_path="/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons"

require_command() {
  command -v "$1" >/dev/null 2>&1 || { printf 'Required command is unavailable: %s\n' "$1" >&2; exit 1; }
}

container_health() {
  local service="$1" container_id
  container_id="$(docker compose ps -q "$service")"
  test -n "$container_id" || { printf 'No running container found for %s.\n' "$service" >&2; return 1; }
  docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id"
}

record_image() {
  local service="$1" container_id image_ref image_id digest
  container_id="$(docker compose ps -q "$service")"
  image_ref="$(docker inspect --format '{{.Config.Image}}' "$container_id")"
  image_id="$(docker inspect --format '{{.Image}}' "$container_id")"
  digest="$(docker image inspect --format '{{join .RepoDigests ", "}}' "$image_id" 2>/dev/null || true)"
  printf 'image service=%s reference=%s id=%s digest=%s\n' "$service" "$image_ref" "$image_id" "${digest:-unavailable}"
}

require_command docker
python3 scripts/check_repo.py
python3 scripts/check_modules.py
docker compose config --quiet
docker compose up --detach --wait --wait-timeout "${COMPOSE_WAIT_TIMEOUT:-180}"
for service in db odoo; do
  health="$(container_health "$service")"
  test "$health" = healthy || { printf 'Service %s did not reach healthy state (state=%s).\n' "$service" "$health" >&2; exit 1; }
  record_image "$service"
done

if docker compose exec --no-TTY db psql -U "${POSTGRES_USER:-odoo}" -d "${POSTGRES_DB:-postgres}" -tAc "SELECT 1 FROM pg_database WHERE datname = '${verify_database}'" | tr -d '[:space:]' | grep -qx '1'; then
  printf 'Verification database %s already exists. Refusing to reuse it; remove it explicitly before rerunning.\n' "$verify_database" >&2
  exit 1
fi

docker compose run --rm --no-deps odoo --addons-path="$addons_path" --http-interface=127.0.0.1 -d "$verify_database" --init "$(IFS=,; printf '%s' "${modules[*]}")" --without-demo=True --stop-after-init
mapfile -t installed_modules < <(docker compose exec --no-TTY db psql -U "${POSTGRES_USER:-odoo}" -d "$verify_database" -Atc "SELECT name || ':' || state FROM ir_module_module WHERE name IN ('csa_core', 'csa_sale', 'csa_distribution', 'csa_allocation', 'csa_stock') ORDER BY name")
expected_modules=('csa_allocation:installed' 'csa_core:installed' 'csa_distribution:installed' 'csa_sale:installed' 'csa_stock:installed')
if [[ "${installed_modules[*]}" != "${expected_modules[*]}" ]]; then
  printf 'Installed-module verification failed. Expected: %s; actual: %s\n' "${expected_modules[*]}" "${installed_modules[*]}" >&2
  exit 1
fi
printf 'Stack verification passed: PostgreSQL healthy, Odoo application-ready, and all five approved add-ons installed.\n'
