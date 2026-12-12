#!/usr/bin/env bash
# Canonical full gate; never delegates to the legacy deployment Compose project.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
exec python3 -B scripts/verification.py "$@"
