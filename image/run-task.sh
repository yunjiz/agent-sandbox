#!/bin/bash
# Runs INSIDE the sandbox: clone -> install packages -> agent -> commit -> export.
# /in (read-only) holds repo.bundle and task.txt; /out receives the results.
set -uo pipefail
git config --global user.name  "sandbox-agent"
git config --global user.email "agent@sandbox.invalid"
# Never commit downloaded packages, even if the repo forgot to ignore them.
printf 'node_modules/\n.venv/\n__pycache__/\n' >~/.gitignore-sandbox
git config --global core.excludesFile ~/.gitignore-sandbox
git clone -q /in/repo.bundle /workspace/repo || exit 90
cd /workspace/repo || exit 90
base=$(git rev-parse HEAD)
git checkout -q -b "agent/${JOB_ID:?}"

if [ -n "${SETUP_CMD:-}" ]; then
  timeout -k 10 "${SETUP_TIMEOUT:-600}" bash -c "$SETUP_CMD" </dev/null >/out/setup.log 2>&1
  setup_exit=$?
  if [ "$setup_exit" -ne 0 ]; then
    echo '{"setup_failed":true}' >/out/result.json
    exit 91
  fi
fi

timeout -k 10 "${AGENT_TIMEOUT:-1200}" opencode run --standalone --auto --format json \
  "$(cat /in/task.txt)" </dev/null >/out/events.jsonl 2>/out/agent.log
agent_exit=$?

# Commit anything the agent left uncommitted, so no work is lost.
git add -A
git diff --cached --quiet || git commit -q -m "Agent changes for job $JOB_ID"
# Export the current work even if the agent switched to another branch.
git checkout -q -B "agent/$JOB_ID"
commits=$(git rev-list --count "$base..HEAD")
git diff "$base" HEAD >/out/changes.patch
[ "$commits" -gt 0 ] && git bundle create -q /out/result.bundle "$base..agent/$JOB_ID"
jq -n --argjson e "$agent_exit" --argjson c "$commits" --arg b "$base" \
  '{agent_exit:$e, commits:$c, base:$b}' >/out/result.json
exit "$agent_exit"
