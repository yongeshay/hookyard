#!/usr/bin/env bash
# Publish review media to the orphan branch `samples`, shared by every milestone (m3/, m4/, m8/, ...).
#
# Two call shapes (both used by workflows):
#   ci/push_samples.sh <dest-dir> <file>...        e.g. ci/push_samples.sh m4 out/base.mp4 out/sheet.jpg   (M4 style)
#   ci/push_samples.sh <local-dir> <dest-dir>      e.g. ci/push_samples.sh out/samples m3/musetalk-cpu     (M3 style)
# Add --replace as the first argument to empty <dest-dir> before copying (otherwise files merge into it).
# SAMPLES_REMOVE="m3 m4 m8" also deletes those top-level folders from the branch in the same rewrite (to free space
# under the 40 MB cap; `real` can never be removed this way).
#
# Rules: only <dest-dir> changes; every other folder on the branch is kept. Same file name = overwritten.
# Files over 8 MB are skipped and named; the whole branch must stay under 40 MB or nothing is pushed.
# The branch is rewritten as ONE fresh commit (no history, so old media never piles up), pushed with
# --force-with-lease against the commit we read, so two workflows writing at once cannot erase each other's
# folders: the loser re-reads and retries. Needs GITHUB_TOKEN, GITHUB_REPOSITORY, `permissions: contents: write`.
# Never prints the token.
set -euo pipefail
replace=0
if [ "${1:-}" = "--replace" ]; then replace=1; shift; fi
[ "$#" -ge 2 ] || { echo "usage: push_samples.sh [--replace] <dest> <file>... | <local-dir> <dest>" >&2; exit 2; }

files=()
if [ "$#" -eq 2 ] && [ -d "$1" ] && [ ! -e "$2" ]; then
  dest="$2"
  while IFS= read -r -d '' f; do files+=("$f"); done < <(find "$1" -maxdepth 1 -type f -print0 | sort -z)
else
  dest="$1"; shift
  files=("$@")
fi
dest="${dest%/}"
if ! [[ "$dest" =~ ^[a-z0-9][a-z0-9_./-]*$ ]] || [[ "$dest" == *..* ]]; then
  echo "samples: bad destination folder '$dest'" >&2; exit 2
fi

remote="${SAMPLES_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
for attempt in 1 2 3 4 5; do
  rm -rf "$work/old" "$work/new"; mkdir -p "$work/new"
  lease=""
  if old_sha=$(git ls-remote --exit-code --heads "$remote" samples 2>/dev/null | cut -f1) && [ -n "$old_sha" ]; then
    git clone --quiet --depth 1 --branch samples "$remote" "$work/old" >/dev/null 2>&1
    old_sha=$(git -C "$work/old" rev-parse HEAD)
    (cd "$work/old" && git ls-files -z | xargs -0 -r -I{} cp --parents {} "$work/new/")
    lease="--force-with-lease=refs/heads/samples:${old_sha}"
  else
    lease="--force-with-lease=refs/heads/samples:"
  fi
  if [ "$replace" = 1 ]; then rm -rf "${work:?}/new/$dest"; fi
  for gone in ${SAMPLES_REMOVE:-}; do
    if [[ "$gone" =~ ^[a-z0-9][a-z0-9_-]*$ ]] && [ "$gone" != "real" ]; then rm -rf "${work:?}/new/$gone"; echo "samples: removing $gone/";
    else echo "samples: refusing to remove '$gone'" >&2; exit 2; fi
  done
  mkdir -p "$work/new/$dest"
  for f in ${files[@]+"${files[@]}"}; do
    [ -f "$f" ] || { echo "samples: missing $f"; continue; }
    size=$(stat -c %s "$f")
    if [ "$size" -gt 8000000 ]; then echo "samples: skip $(basename "$f") ($size bytes, over 8 MB)"; continue; fi
    cp "$f" "$work/new/$dest/"
  done
  total=$(du -sb --exclude=.git "$work/new" | cut -f1)
  if [ "$total" -gt 40000000 ]; then echo "samples: branch would be $total bytes (over 40 MB); not pushing" >&2; exit 1; fi
  if [ -d "$work/old" ] && diff -rq --exclude=.git "$work/old" "$work/new" >/dev/null 2>&1; then
    echo "samples: nothing to change"; exit 0
  fi
  git -C "$work/new" init --quiet
  git -C "$work/new" checkout --quiet --orphan samples
  git -C "$work/new" add -A
  git -C "$work/new" -c user.name="hookyard-ci" -c user.email="ci@users.noreply.github.com" \
      commit --quiet -m "samples: $dest" || { echo "samples: nothing to commit"; exit 0; }
  if git -C "$work/new" push --quiet "$lease" "$remote" HEAD:refs/heads/samples >/dev/null 2>&1; then
    echo "samples: wrote $dest ($total bytes on branch)"; exit 0
  fi
  echo "samples: push attempt $attempt failed (someone else wrote first?), re-reading and retrying"; sleep $((attempt * 3))
done
echo "samples: could not push after retries" >&2; exit 1
