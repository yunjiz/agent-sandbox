#!/bin/bash
# Updates a dispatcher that runs as a service, without losing work: lets running jobs finish, starts no new ones
# meanwhile, gets the newest version from GitHub, and starts again.
set -euo pipefail
cd "$(dirname "$0")"

main() {  # in a function, so that bash has read all of it before git replaces this file
  local was_paused=true
  [ "$(git branch --show-current)" = main ] || { echo "switch to the main branch first: git switch main" >&2; exit 1; }
  if ! git diff --quiet HEAD; then
    echo "you have changes that an update could overwrite. Settings belong in config.local.toml. Changed:" >&2
    git diff --name-only HEAD >&2
    exit 1
  fi
  ./agentctl health | grep -q '"paused": true' || was_paused=false
  # Up to the point where anything changes, a failure or Ctrl-C lets jobs start again.
  [ $was_paused = true ] || trap './agentctl resume' EXIT
  ./agentctl pause --wait
  git pull --ff-only

  trap 'echo "The update failed, so the queue stays paused. Fix the problem and run ./update.sh again, or: ./agentctl resume" >&2' EXIT
  .venv/bin/pip install -q -r requirements.txt
  ./setup.sh
  systemctl --user restart agent-dispatcher
  for _ in $(seq 30); do
    if ./agentctl health >/dev/null 2>&1; then
      trap - EXIT
      if [ $was_paused = true ]; then
        echo "Updated. The queue was paused before, and still is: ./agentctl resume"
      else
        ./agentctl resume
        echo "Updated to $(git log -1 --format='%h %s')"
      fi
      exit 0
    fi
    sleep 1
  done
  echo "the dispatcher does not answer: journalctl --user -u agent-dispatcher -n 50" >&2
  exit 1
}
main
