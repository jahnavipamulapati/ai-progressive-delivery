#!/usr/bin/env bash
# Checks that every tool needed for the project is installed and working.
# Run from the repo root:  bash scripts/check-tools.sh

missing=0

check() {
  name="$1"; shift
  if "$@" >/dev/null 2>&1; then
    printf '  [ok]      %s\n' "$name"
  else
    printf '  [MISSING] %s\n' "$name"
    missing=1
  fi
}

echo "Checking tools..."
check "git"                       git --version
check "docker (daemon reachable)" docker info
check "kind"                      kind version
check "kubectl"                   kubectl version --client
check "helm"                      helm version
check "python 3.10 or newer"      python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'
check "python venv module"        python3 -m venv --help

echo
if [ "$missing" -eq 0 ]; then
  echo "All set. You can start Day 2."
else
  echo "Some tools are missing. Fix the [MISSING] lines above and run this again."
  exit 1
fi
