#!/usr/bin/env bash
# Creates or updates the incident agent's Secret from hidden prompts.
# Nothing is written to a file in the repo or shown on screen.
#   GEMINI_API_KEY   required
#   GITHUB_TOKEN     optional (higher GitHub rate limit for reading); Enter to skip
#   GITHUB_PR_TOKEN  optional (only needed to open rollback PRs);     Enter to skip
set -euo pipefail

DIR="$(mktemp -d)"; chmod 700 "$DIR"
trap 'rm -rf "$DIR"' EXIT

read -r -s -p "GEMINI_API_KEY (required): " v; echo
[ -n "$v" ] || { echo "GEMINI_API_KEY is required, nothing created"; exit 1; }
printf %s "$v" > "$DIR/GEMINI_API_KEY"
read -r -s -p "GITHUB_TOKEN (optional, Enter to skip): " v; echo
[ -z "$v" ] || printf %s "$v" > "$DIR/GITHUB_TOKEN"
read -r -s -p "GITHUB_PR_TOKEN (optional, Enter to skip): " v; echo
[ -z "$v" ] || printf %s "$v" > "$DIR/GITHUB_PR_TOKEN"
unset v

kubectl create namespace ops --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl create secret generic incident-agent-secrets -n ops \
  --from-file="$DIR" --dry-run=client -o yaml | kubectl apply -f -
echo "keys stored:" $(ls "$DIR")
