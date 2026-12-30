#!/usr/bin/env bash
# Merge the latest official Crafty into main. Run by sync-upstream.yml.
#
# Everything is retried on each run, so an update that was held back goes in by
# itself once main (or the update's own pull request) has the fix it needed.
#
# Writes `ref` to GITHUB_OUTPUT: the branch that still needs the Tests check.
set -uo pipefail

UPSTREAM_URL="${UPSTREAM_URL:-https://gitlab.com/crafty-controller/crafty-4.git}"
UPSTREAM_BRANCH="${UPSTREAM_BRANCH:-master}"
BRANCH="sync/upstream"
ISSUE_TITLE="Official Crafty update conflicts with this fork"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"

die() { echo "::error::$*"; exit 1; }

open_pr() {
  gh pr list --state open --head "$BRANCH" --json number,isCrossRepository \
    --jq '[.[] | select(.isCrossRepository | not)][0].number // empty'
}

open_issue() {
  gh issue list --state open --limit 200 --json number,title \
    --jq "[.[] | select(.title == \"$ISSUE_TITLE\")][0].number // empty"
}

# Merge $1 into the current branch. On conflict, list the files and undo.
merge() {
  git merge --no-edit -m "$2" "$1" && return 0
  git diff --name-only --diff-filter=U > "$TMP/conflicts"
  git merge --abort
  return 1
}

# A new venv every time, so a dropped requirement can't hide behind an old one.
run_tests() {
  rm -rf "$TMP/venv"
  {
    python -m venv "$TMP/venv" &&
      "$TMP/venv/bin/pip" install --quiet -r requirements.txt pytest &&
      "$TMP/venv/bin/python" -m pytest -q
  } 2>&1 | tee "$TMP/pytest.log"
}

close_conflict_issue() {
  local issue
  issue="$(open_issue)"
  if [[ -n "$issue" ]]; then
    gh issue close "$issue" --comment "Official Crafty is now merged into main."
  fi
}

report_conflict() {
  local issue
  {
    printf 'Merging official Crafty **%s** (`%s`) conflicts in:\n\n' "$version" "$sha"
    printf '```\n%s\n```\n\n' "$(cat "$TMP/conflicts")"
    printf 'Nothing was merged. To resolve it:\n\n'
    printf '```bash\ngit fetch origin\ngit switch main && git pull\n'
    printf 'git merge origin/upstream\n# fix the files above, then\n'
    printf 'git commit && git push\n```\n'
  } > "$TMP/body.md"
  issue="$(open_issue)" || die "Could not list issues"
  if [[ -n "$issue" ]]; then
    gh issue edit "$issue" --body-file "$TMP/body.md"
  else
    gh issue create --title "$ISSUE_TITLE" --body-file "$TMP/body.md"
  fi || die "Could not report the conflict"
}

report_pr() {
  local reason="$1" title="Update to official Crafty $version"
  {
    printf 'Merges official Crafty **%s** (`%s`) into `main`.\n\n%s\n\n' \
      "$version" "$sha" "$reason"
    printf 'The sync tries this again on every run and merges it by itself once '
    printf 'the tests pass. Fixes can go on `main` or on this branch.\n'
  } > "$TMP/body.md"
  if [[ -n "$pr" ]]; then
    # Never force: the branch may hold fixes someone pushed.
    git push origin "HEAD:refs/heads/$BRANCH" ||
      echo "::warning::Could not refresh $BRANCH; it keeps its old commits"
    gh pr edit "$pr" --title "$title" --body-file "$TMP/body.md"
  else
    # No open pull request, so anything on the branch is left over.
    git push --force origin "HEAD:refs/heads/$BRANCH" || die "Could not push $BRANCH"
    gh pr create --base main --head "$BRANCH" --title "$title" --body-file "$TMP/body.md"
  fi || die "Could not write the pull request"
  echo "ref=$BRANCH" >> "$GITHUB_OUTPUT"
}

main() {
  local official="refs/remotes/official/$UPSTREAM_BRANCH" tested_main reason="" attempt

  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  git remote add official "$UPSTREAM_URL" 2>/dev/null || true
  git fetch --quiet official "$UPSTREAM_BRANCH" || die "Could not fetch official Crafty"
  git push --force origin "$official:refs/heads/upstream" || die "Could not update upstream"

  sha="$(git rev-parse --short "$official")"
  version="$(git show "$official:app/config/version.json" | python -c \
    'import json,sys; v=json.load(sys.stdin); print(v["major"], v["minor"], v["sub"], sep=".")')" ||
    die "Could not read the official version"
  pr="$(open_pr)" || die "Could not list pull requests"

  for attempt in 1 2 3; do
    git fetch --quiet origin "+refs/heads/*:refs/remotes/origin/*" || die "Could not fetch main"
    tested_main="$(git rev-parse origin/main)"
    if git merge-base --is-ancestor "$official" origin/main; then
      echo "main already contains official Crafty $version ($sha)"
      close_conflict_issue
      return 0
    fi

    if [[ -n "$pr" ]]; then
      git switch --quiet -C "$BRANCH" "origin/$BRANCH" || die "Could not check out $BRANCH"
    else
      git switch --quiet -C "$BRANCH" origin/main || die "Could not check out main"
    fi
    if ! merge origin/main "Merge main into $BRANCH" ||
      ! merge "$official" "Merge official Crafty $version ($sha)"; then
      report_conflict
      return 0
    fi

    if ! run_tests; then
      reason="**Tests failed**, so this was not merged:"$'\n\n```\n'"$(tail -40 "$TMP/pytest.log")"$'\n```'
      break
    fi

    if git push origin HEAD:refs/heads/main; then
      echo "Merged official Crafty $version ($sha) into main." | tee -a "$GITHUB_STEP_SUMMARY"
      echo "ref=main" >> "$GITHUB_OUTPUT"
      close_conflict_issue
      return 0
    fi

    git fetch --quiet origin main
    if [[ "$(git rev-parse origin/main)" == "$tested_main" ]]; then
      reason="All tests passed, but GitHub refused the push to \`main\`. Check the branch rules."
      break
    fi
    reason="All tests passed, but \`main\` kept changing during the run."
    echo "main moved during attempt $attempt"
  done

  report_pr "$reason"
}

# One function, so switching branches can't change the script while it runs.
main "$@"
exit
