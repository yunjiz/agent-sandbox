#!/bin/bash
# Runs INSIDE the sandbox: clone -> install packages -> agent -> commit -> export.
# /in (read-only) holds repo.bundle and task.txt; /out receives the results.
# A follow-up also has session.json and session-id (the earlier conversation), history.txt
# (a summary, in case that cannot be loaded) and note.txt (what the code is now).
# While the agent works, /out also gets checkpoints, from which a new sandbox can go on if this one is cut off.
# MODE is the kind of job: code (the default) or plan. Reviews have their own script. SEARCH=1 allows web search.
# ASK=1 lets the agent ask the user something: that ends the job, and the reply starts a follow-up.
set -uo pipefail
[ "${MODE:-code}" != review ] || exec run-review
git config --global user.name  "sandbox-agent"
git config --global user.email "agent@sandbox.invalid"
# Never commit downloaded packages, even if the repo forgot to ignore them.
printf 'node_modules/\n.venv/\n__pycache__/\ntarget/\n.gradle/\n' >~/.gitignore-sandbox
git config --global core.excludesFile ~/.gitignore-sandbox
git clone -q /in/repo.bundle /workspace/repo || exit 90
cd /workspace/repo || exit 90
original=$(git rev-parse HEAD)
# A follow-up starts from the earlier work instead of the original code.
base=$(git rev-parse -q --verify refs/remotes/origin/agent-sandbox/start) || base=$original
git checkout -q --no-track -b "agent/${JOB_ID:?}" "$base"

if [ -n "${SETUP_CMD:-}" ]; then
  timeout -k 10 "${SETUP_TIMEOUT:-600}" bash -c "$SETUP_CMD" </dev/null >/out/setup.log 2>&1
  setup_exit=$?
  if [ "$setup_exit" -ne 0 ]; then
    echo '{"setup_failed":true}' >/out/result.json
    exit 91
  fi
fi

# OpenCode adds this file to every conversation, next to the repo's own AGENTS.md.
if [ "${MODE:-code}" = plan ]; then
  cp /usr/local/share/agent-plan.md ~/.config/opencode/AGENTS.md
else
  { cat /usr/local/share/agent-instructions.md
    [ "${ASK:-}" != 1 ] || cat /usr/local/share/agent-ask.md
    if [ -n "${TEST_CMD:-}" ]; then
      printf '\nThe check runs these commands from the top folder of the repo:\n```\n'
      [ -z "${SETUP_CMD:-}" ] || printf '%s\n' "$SETUP_CMD"
      printf '%s\n```\n' "$TEST_CMD"
    else
      printf '\nNobody has set up a check for this repo. Find out how its tests are run, for example in its README or CI settings, and run them yourself.\n'
    fi
    [ "${SEARCH:-}" != 1 ] || cat /usr/local/share/agent-web.md
    printf '\nFor the user it is now %s. The clock in this sandbox uses UTC.\n' "${NOW:-the same time}"
  } >~/.config/opencode/AGENTS.md
fi
# Do not offer a search that cannot work. And the model server ends each stretch of thinking at THINKING tokens, after
# which the model has to act: otherwise it can spend all of its time on one thought.
settings=~/.config/opencode/opencode.jsonc
jq --argjson thinking "${THINKING:-0}" --arg search "${SEARCH:-}" --arg ask "${ASK:-}" '
  if $search != "1" then .websearch = false else . end | if $ask != "1" then .permission.question = "deny" else . end
  | if $thinking > 0 then .providers[].models[].body.thinking_token_budget = $thinking else . end' $settings >/tmp/settings &&
  cp /tmp/settings $settings

# Always named, because a continued conversation otherwise stays in the mode it was in.
options=(--agent build) session="" resumed=false
[ "${MODE:-code}" = plan ] && options=(--agent plan)
if [ -f /in/session.json ] && [ -f /in/session-id ]; then
  if timeout -k 5 60 opencode session import --standalone /in/session.json </dev/null >/out/session.log 2>&1; then
    session=$(cat /in/session-id) resumed=true
    options+=(-s "$session")
  fi  # otherwise start a new conversation; result.json says so
fi

task=$(cat /in/task.txt)
if [ -f /in/history.txt ]; then
  [ "$resumed" = true ] || context=$(cat /in/history.txt)$'\n\n'
  task="${context:-}$(cat /in/note.txt) Read files again before you change them."$'\n\nNew request:\n'"$task"
fi

# Saves the files and the conversation as they are now. A git folder of its own leaves the agent's repo and its
# staged files alone. Everything is made in /tmp first, so that /out never holds half a file or a huge one.
checkpoint() {  # checkpoint <number>
  local git=(timeout 100 git --git-dir=/tmp/checkpoint.git --work-tree=/workspace/repo) to=/out/checkpoint-$1 id tree parent old
  [ -d /tmp/checkpoint.git ] || {
    git init -q --bare /tmp/checkpoint.git
    echo /workspace/repo/.git/objects >/tmp/checkpoint.git/objects/info/alternates
  }
  rm -f /tmp/saved.*
  id=$(timeout 10 jq -rR 'fromjson? | .sessionID? // empty' /out/events.jsonl | head -n 1)
  [ -z "$id" ] || timeout -k 5 60 opencode session export --standalone "$id" </dev/null >/tmp/saved.json
  parent=$(git rev-parse HEAD) && "${git[@]}" read-tree -m "$parent" && "${git[@]}" add -A && tree=$("${git[@]}" write-tree) &&
    "${git[@]}" update-ref refs/heads/checkpoint "$("${git[@]}" commit-tree "$tree" -p "$parent" -m "Unfinished work")" &&
    "${git[@]}" bundle create -q /tmp/saved.bundle "$original..checkpoint" || return
  [ "$(stat -c %s /tmp/saved.bundle)" -le 50000000 ] || return
  if [ -s /tmp/saved.json ] && [ "$(stat -c %s /tmp/saved.json)" -le 20000000 ]; then
    cp -T --remove-destination /tmp/saved.json "$to.json" && echo "$id" >"$to-id"
  fi
  cp -T --remove-destination /tmp/saved.bundle "$to.tmp" && sync "$to".* && mv -fT "$to.tmp" "$to.bundle" || return
  for old in /out/checkpoint-*; do  # keep this one and the one before
    case "$old" in "$to"[-.]*|/out/checkpoint-$(($1 - 1))[-.]*) ;; *) rm -rf "$old" ;; esac
  done
}
checkpoints() {
  local n=0 seen="" now
  while sleep "$CHECKPOINT_S"; do
    now=$(stat -c %s /out/events.jsonl)
    # Nothing new: writing anyway would hide from the dispatcher that the agent hangs.
    [ "$now" = "$seen" ] || { checkpoint $((n + 1)) && seen=$now n=$((n + 1)); }
  done
}
saver=""
if [ "${CHECKPOINT_S:-0}" -gt 0 ]; then
  checkpoints >/dev/null 2>&1 &
  saver=$!
fi

: >/out/events.jsonl
timeout -k 10 "${AGENT_TIMEOUT:-1200}" opencode run --standalone --auto --format json "${options[@]}" \
  "$task" </dev/null >/out/events.jsonl 2>/out/agent.log &
agent=$!
# Nobody can answer in here: OpenCode cancels the question and tells the agent to guess. So stop it there. The
# dispatcher finds the question in the events.
if [ "${ASK:-}" = 1 ]; then
  { grep -qm1 '"type":"tool",[^{}]*"tool":"question"' < <(tail -n +1 -f /out/events.jsonl) && touch /tmp/asked && kill "$agent"; } 2>/dev/null &
fi
wait "$agent"
agent_exit=$?
[ ! -e /tmp/asked ] || agent_exit=0
[ -z "$saver" ] || kill "$saver"

# Commit anything the agent left uncommitted, so no work is lost.
git add -A
git diff --cached --quiet || git commit -q -m "Agent changes for job $JOB_ID"
# Export the current work even if the agent switched to another branch.
git checkout -q -B "agent/$JOB_ID"
commits=$(git rev-list --count "$base..HEAD")
git diff "$base" HEAD >/out/changes.patch
# If the earlier work was never checked, export it even when there is nothing to add. A plan has no result but its text.
[ "${MODE:-code}" = plan ] || { [ "$commits" -gt 0 ] || [ -f /in/unchecked ]; } && git bundle create -q /out/result.bundle "$original..agent/$JOB_ID"

# Save the conversation, so that a follow-up job can continue it. Failing here is not a problem.
# The agent may have replaced files with pipes that never end, so check first and limit the time.
if [ -z "$session" ] && [ -f /out/events.jsonl ]; then
  session=$(timeout 10 jq -rR 'fromjson? | .sessionID? // empty' /out/events.jsonl 2>/dev/null | head -n 1)
fi
saved=$(mktemp)
if [ -n "$session" ] &&
   timeout -k 5 60 opencode session export --standalone "$session" </dev/null >"$saved" 2>/dev/null &&
   [ -s "$saved" ] && [ "$(stat -c %s "$saved")" -le 20000000 ]; then
  rm -rf /out/session-id
  mv -fT "$saved" /out/session.json && echo "$session" >/out/session-id
fi

# Always last: the dispatcher takes this file to mean that everything above is complete.
jq -n --argjson e "$agent_exit" --argjson c "$commits" --arg b "$base" --argjson r "$resumed" \
  '{agent_exit:$e, commits:$c, base:$b, session_resumed:$r}' >/out/result.json
rm -rf /out/checkpoint-*
exit "$agent_exit"
