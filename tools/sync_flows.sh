#!/usr/bin/env bash
# Collect ETF flow data and, after a successful run, commit ONLY data/flows/,
# then pull --rebase origin main and push. Never force-pushes.
#
# Intended command for the box routine (Mon–Sat 19:00 VN):
#   bash /workspace/mts/Sektorscan/tools/sync_flows.sh
#
# Options:
#   --dry-run   Run the collector, show what would be committed, do not commit or push.
# Any other arguments are passed through to tools/collect_etf_flows.py.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

DRY_RUN=0
COLLECT_ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--dry-run" ]]; then
    DRY_RUN=1
  else
    COLLECT_ARGS+=("$arg")
  fi
done

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "sync_flows: $ROOT is not a git work tree" >&2
  exit 1
fi

if [[ -d .git/rebase-merge || -d .git/rebase-apply ]]; then
  echo "sync_flows: a rebase is already in progress; refusing to run" >&2
  exit 1
fi

branch="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$branch" != "main" ]]; then
  echo "sync_flows: must run on main (currently $branch)" >&2
  exit 1
fi

# Allow a dirty data/flows/ (the collector will rewrite it). Anything else
# would block a safe pull --rebase, so stop rather than mix commits.
if git status --porcelain --untracked-files=normal | grep -vE '(^.. data/flows/)|(^.. tools/\.cache/)' | grep -q .; then
  echo "sync_flows: working tree has changes outside data/flows/; refusing to run:" >&2
  git status --porcelain
  exit 1
fi

echo "sync_flows: fetching origin/main"
git fetch origin
if ! git pull --rebase origin main; then
  echo "sync_flows: initial pull --rebase failed; aborting rebase" >&2
  git rebase --abort >/dev/null 2>&1 || true
  exit 1
fi

echo "sync_flows: running collector"
python3 tools/collect_etf_flows.py "${COLLECT_ARGS[@]+"${COLLECT_ARGS[@]}"}"

git add -- data/flows/

if git diff --cached --quiet -- data/flows/; then
  echo "sync_flows: no flow-data changes to commit"
  exit 0
fi

asof=""
if [[ -f data/flows/latest.json ]]; then
  asof="$(python3 -c "import json; print(json.load(open('data/flows/latest.json')).get('asof_date') or '')" 2>/dev/null || true)"
fi
if [[ -n "$asof" ]]; then
  message="data: ETF-Flüsse aktualisieren (Stand ${asof})"
else
  message="data: ETF-Flüsse aktualisieren"
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "sync_flows: dry-run, would commit and push:"
  echo "  $message"
  git diff --cached --stat -- data/flows/
  git restore --staged -- data/flows/
  echo "sync_flows: dry-run complete (not committed, not pushed)"
  exit 0
fi

git commit -m "$message"

echo "sync_flows: pull --rebase origin main"
if ! git pull --rebase origin main; then
  echo "sync_flows: rebase after commit failed; aborting rebase (local commit kept, not pushed)" >&2
  git rebase --abort >/dev/null 2>&1 || true
  exit 1
fi

# Never force-push.
echo "sync_flows: pushing to origin/main"
if ! git push origin main; then
  echo "sync_flows: push rejected; not force-pushing. Resolve on main and retry." >&2
  exit 1
fi

echo "sync_flows: done  $(git log -1 --format='%h %s')"
