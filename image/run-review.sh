#!/bin/bash
# Runs INSIDE the sandbox for MODE=review: look for problems, then try to disprove them.
# /in (read-only) holds repo.bundle, changes.patch and request.txt; /out receives the results.
# The dispatcher decides what to believe, see dispatcher/review.py.
set -uo pipefail
deadline=$(($(date +%s) + ${AGENT_TIMEOUT:-1200}))
# The code may be a stranger's, so its own instructions to agents must not reach the reviewer.
export OPENCODE_DISABLE_PROJECT_CONFIG=1 OPENCODE_DISABLE_CLAUDE_CODE=1
settings=~/.config/opencode/opencode.jsonc
jq '.websearch = false' $settings >/tmp/settings && cp /tmp/settings $settings

git clone -q /in/repo.bundle /workspace/repo || exit 90
cd /workspace/repo || exit 90
git update-ref refs/remotes/origin/main-before HEAD
git checkout -q --detach refs/remotes/origin/agent-sandbox/start || exit 90
if [ -n "${SETUP_CMD:-}" ]; then  # a review without packages is still useful
  timeout -k 10 "${SETUP_TIMEOUT:-600}" bash -c "$SETUP_CMD" </dev/null >/out/setup.log 2>&1
fi

ask() {  # ask <prompt file> <result file> <its list>
  local prompt session options=()
  prompt=$(cat "$1")
  [ -z "${NOTE:-}" ] || prompt+=$'\n\n'"The user also said: $NOTE"
  [ -z "${TEST_CMD:-}" ] || prompt+=$'\n\n'"The repo's own tests run with: $TEST_CMD"
  for _ in 1 2; do
    timeout -k 10 $((deadline - $(date +%s) > 1 ? deadline - $(date +%s) : 1)) \
      opencode run --standalone --auto --format json "${options[@]}" "$prompt" </dev/null 2>>/out/agent.log | tee /tmp/events >>/out/events.jsonl
    local code=${PIPESTATUS[0]}
    [ $code = 0 ] || return $code
    jq -e ".$3 | type == \"array\"" "$2" >/dev/null 2>&1 && return 0
    session=$(jq -rR 'fromjson? | .sessionID? // empty' /tmp/events | head -n 1)
    [ -z "$session" ] || options=(-s "$session")
    prompt="$2 is missing or is not valid JSON of the form {\"$3\": [...]}. Write it now."
  done
}

ask /usr/local/share/agent-review.md /workspace/findings.json findings
code=$?
if [ $code = 0 ] && jq -e '.findings | length > 0' /workspace/findings.json >/dev/null 2>&1; then
  jq '.findings |= (to_entries | map({id: (.key + 1)} + (.value | if type == "object" then . else {} end)))' \
    /workspace/findings.json >/workspace/candidates.json
  # The first pass may have changed files while trying things out.
  git reset -q --hard && git clean -qfd
  ask /usr/local/share/agent-review-check.md /workspace/verdicts.json verdicts
  code=$?
fi
cp /workspace/findings.json /workspace/verdicts.json /out/ 2>/dev/null
# Always last: the dispatcher takes this file to mean that everything above is complete.
echo "{\"agent_exit\":$code}" >/out/result.json
exit $code
