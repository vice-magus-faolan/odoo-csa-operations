#!/usr/bin/env bash
# Same full canonical gate, plus temporary approved localhost application probe.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
exec python3 scripts/verification.py --stack
