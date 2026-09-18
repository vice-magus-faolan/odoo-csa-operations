# Cycle 1 remote development environment

This repository's Odoo runtime is confined to the remote task worktree. It is not a production deployment.

## Resource and network boundary

`docker-compose.yml` limits PostgreSQL to 0.75 CPU / 768 MiB and Odoo to 1.5 CPU / 1 GiB. Plan for at least 2.25 CPU and 1.75 GiB of available Docker capacity, plus image-pull and volume overhead.

PostgreSQL has no host port. Odoo binds only a Compose-resolved localhost port; inspect it with `docker compose port odoo 8069`. It is not reachable from the network without a separate operator action. The stack uses named `postgres-data` and `odoo-data` volumes. The source add-on mount is read-only.

The Odoo process receives the remote worktree's project group as a supplementary group so it can read the bind-mounted add-ons without running as root. The default `ODOO_ADDONS_GID=1002` matches the designated host; if that group changes, set the value to `stat -c %g addons` before startup.

## Startup

Run these commands from the isolated remote worktree:

```bash
cp .env.example .env
# Change only development-local values. Never commit .env or real credentials.
docker compose pull
docker compose up --detach --wait --wait-timeout 180
docker compose ps
odoo_endpoint="$(docker compose port odoo 8069)"
curl --fail --show-error "http://${odoo_endpoint}/web/database/selector" >/dev/null
```

The development credentials in `.env.example` are deliberately non-production defaults, not a secret-management mechanism.
Odoo initializes its `base` module in the configured `POSTGRES_DB` so a fresh stack has an application-ready database; the CSA install proof uses a separate `VERIFY_DATABASE`.

## Verification and retention

```bash
./scripts/verify.sh
./scripts/verify_stack.sh
```

`verify_stack.sh` fails closed if its isolated `csa_cycle1_verify` database already exists. It never silently removes a database or volume. Retain that database as verification evidence. For a deliberate repeat without deletion, use a distinct explicit database name, for example `VERIFY_DATABASE=csa_cycle1_verify_retry ./scripts/verify_stack.sh`.

The script prints each running service's image reference, immutable local image ID, and registry digest when Docker has one. Save that output in the task handoff.

## Teardown and recovery

```bash
# Stop containers while retaining named volumes and the verification database.
docker compose down

# Recover the retained environment.
docker compose up --detach --wait --wait-timeout 180

# Destructive reset: only after deciding retained data is disposable.
docker compose down --volumes
```

If startup fails, inspect `docker compose ps` and `docker compose logs --tail=200 db odoo`, correct the cause, then run `docker compose up --detach --wait` again. Do not use `down --volumes` as routine recovery.
