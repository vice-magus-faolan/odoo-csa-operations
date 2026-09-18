#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

git diff --check
python3 scripts/check_repo.py
python3 scripts/check_modules.py
docker compose config --quiet
printf 'Canonical repository verification passed.\n'
