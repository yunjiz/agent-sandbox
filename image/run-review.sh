#!/bin/bash
# Runs INSIDE the sandbox for MODE=review: look for problems, then try to disprove them.
# /in (read-only) holds repo.bundle, changes.patch and request.txt; /out receives the results.
# The dispatcher decides what to believe, see dispatcher/review.py.
set -uo pipefail
# All of the time, setup included, is divided here: 70% to find problems, 10% to write them down if that was
# not enough, and what is left to check them. Findings that were not checked in time are kept and marked.
total=$((${AGENT_TIMEOUT:-600} - 5)) begin=$(date +%s)
find_until=$((begin + total * 7 / 10)) write_until=$((begin + total * 8 / 10)) check_until=$((begin + total))
# The code may be a stranger's, so its own instructions to agents must not reach the reviewer.
export OPENCODE_DISABLE_PROJECT_CONFIG=1 OPENCODE_DISABLE_CLAUDE_CODE=1
# The model server ends each stretch of thinking at this many tokens, and the model then has to act.
settings=~/.config/opencode/opencode.jsonc
jq --argjson thinking "${THINKING:-0}" '.websearch = false
  | if $thinking > 0 then .providers[].models[].body.thinking_token_budget = $thinking else . end' $settings >/tmp/settings &&
  cp /tmp/settings $settings

git clone -q /in/repo.bundle /workspace/repo || exit 90
cd /workspace/repo || exit 90
git update-ref refs/remotes/origin/main-before HEAD
git checkout -q --detach refs/remotes/origin/agent-sandbox/start || exit 90
if [ -n "${SETUP_CMD:-}" ]; then  # a review without packages is still useful
  timeout -k 5 $((total / 4)) bash -c "$SETUP_CMD" </dev/null >/out/setup.log 2>&1
fi

usable() { jq -e ".$2 | type == \"array\"" "$1" >/dev/null 2>&1; }  # usable <result file> <its list>

session=
say() {  # say <until> <text>: one message to the agent, in the same conversation if there is one
  local left=$(($1 - $(date +%s))) options=()
  [ $left -gt 0 ] || return 124
  [ -z "$session" ] || options=(-s "$session")
  timeout -k 5 $left opencode run --standalone --auto --format json "${options[@]}" "$2" \
    </dev/null 2>>/out/agent.log | tee /tmp/events >>/out/events.jsonl
  local code=${PIPESTATUS[0]}
  [ -n "$session" ] || session=$(jq -rR 'fromjson? | .sessionID? // empty' /tmp/events | head -n 1)
  [ $code != 137 ] || code=124
  return $code
}

ask() {  # ask <prompt file> <result file> <its list> <until>: a new conversation, reminded once of the result
  local prompt minutes=$((($4 - $(date +%s) + 30) / 60))
  prompt=$(cat "$1")$'\n\n'"You have about $((minutes > 0 ? minutes : 1)) minutes."
  [ -z "${NOTE:-}" ] || prompt+=$'\n\n'"The user also said: $NOTE"
  [ -z "${TEST_CMD:-}" ] || prompt+=$'\n\n'"The repo's own tests run with: $TEST_CMD"
  session=
  say "$4" "$prompt" || return
  usable "$2" "$3" || say "$4" "$2 is missing or is not valid JSON of the form {\"$3\": [...]}. Write it now."
}

cut=false
ask /usr/local/share/agent-review.md /workspace/findings.json findings $find_until
code=$?
if [ $code = 124 ]; then
  cut=true
  usable /workspace/findings.json findings || say $write_until "Your time is up. Do not look any further. Write what you have found \
so far to /workspace/findings.json now, as {\"findings\": [...]}. Leave out what you have not seen fail."
fi
if usable /workspace/findings.json findings; then
  code=0
  if jq -e '.findings | length > 0' /workspace/findings.json >/dev/null; then
    jq '.findings |= (to_entries | map({id: (.key + 1)} + (.value | if type == "object" then . else {} end)))' \
      /workspace/findings.json >/workspace/candidates.json
    # The first pass may have changed files while trying things out.
    git reset -q --hard && git clean -qfd
    ask /usr/local/share/agent-review-check.md /workspace/verdicts.json verdicts $check_until
  fi
elif [ $code = 0 ]; then
  code=1
  echo "the reviewer gave no usable list of findings" >>/out/agent.log
fi
cp /workspace/findings.json /workspace/verdicts.json /out/ 2>/dev/null
# Always last: the dispatcher takes this file to mean that everything above is complete.
echo "{\"agent_exit\":$code,\"cut\":$cut}" >/out/result.json
exit $code
