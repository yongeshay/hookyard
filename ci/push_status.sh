#!/usr/bin/env bash
# Usage: ci/push_status.sh <path-on-ci-status-branch> <local-json-file>
# Puts the JSON file on the orphan branch `ci-status` (created if missing). Needs GITHUB_TOKEN,
# GITHUB_REPOSITORY and `permissions: contents: write`. Never prints the token.
set -euo pipefail
dest="$1"; src="$2"
remote="https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
for attempt in 1 2 3 4 5; do
  rm -rf "$work/repo"
  if git ls-remote --exit-code --heads "$remote" ci-status >/dev/null 2>&1; then
    git clone --quiet --depth 1 --branch ci-status "$remote" "$work/repo" >/dev/null 2>&1
  else
    git init --quiet "$work/repo"
    git -C "$work/repo" checkout --quiet --orphan ci-status
    git -C "$work/repo" remote add origin "$remote"
  fi
  mkdir -p "$work/repo/$(dirname "$dest")"
  cp "$src" "$work/repo/$dest"
  git -C "$work/repo" add -A
  if git -C "$work/repo" diff --cached --quiet; then echo "ci-status: nothing to change"; exit 0; fi
  git -C "$work/repo" -c user.name="hookyard-ci" -c user.email="ci@users.noreply.github.com" \
      commit --quiet -m "ci-status: $dest"
  if git -C "$work/repo" push --quiet origin ci-status >/dev/null 2>&1; then
    echo "ci-status: wrote $dest"; exit 0
  fi
  echo "ci-status: push attempt $attempt failed, retrying"; sleep $((attempt * 2))
done
echo "ci-status: could not push after retries" >&2
exit 1
