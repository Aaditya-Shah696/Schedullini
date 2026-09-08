#!/usr/bin/env bash
# Local best-effort secrets gate for the pre-commit hook (see
# .pre-commit-config.yaml). CI's secrets-scan job is the authoritative gate;
# this just gives contributors fast feedback if they have gitleaks on PATH.
set -euo pipefail
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks protect --staged --config .gitleaks.toml -v
else
  echo "gitleaks not on PATH - skipping local scan (CI secrets-scan job still gates this push)."
  echo "Install: https://github.com/gitleaks/gitleaks/releases"
fi
