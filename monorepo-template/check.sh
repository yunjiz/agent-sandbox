#!/bin/bash
# Usage: ./check.sh [--setup | --test] [project ...]
# Installs and tests projects. With no names: those changed since the main branch.
set -uo pipefail
cd "$(dirname "$0")" || exit 1
setup=1 test=1
case "${1:-}" in
  --setup) test=0; shift ;;
  --test) setup=0; shift ;;
esac

if [ $# -gt 0 ]; then
  names=("$@")
else
  base=$(git rev-parse -q --verify origin/HEAD || git rev-parse -q --verify origin/main || git rev-parse HEAD)
  mapfile -t names < <({ git diff --name-only "$base"; git ls-files -o --exclude-standard; } |
    sed -n 's#^"\{0,1\}projects/\([^/]*\)/.*#\1#p' | sort -u)
fi
[ ${#names[@]} -gt 0 ] || echo "No projects changed."

check() {
  [[ $1 =~ ^[a-z0-9][a-z0-9-]*$ ]] || { echo "use only a-z, 0-9 and - in the name"; return 1; }
  [ -d "projects/$1" ] || { echo "removed"; return 0; }
  cd "projects/$1" || return 1
  if [ -z "$(find tests -type f 2>/dev/null | head -1)" ]; then
    # The dispatcher first runs only the tests that existed before; a new project has none.
    [ "${CHECK:-}" = original ] && { echo "new project, no earlier tests"; return 0; }
    echo "there are no tests in projects/$1/tests"; return 1
  fi
  [ -e package.json ] || [ -e requirements.txt ] || { echo "needs a package.json or requirements.txt"; return 1; }
  if [ -e requirements.txt ]; then
    if [ $setup = 1 ]; then
      python3 -m venv .venv && .venv/bin/pip install -q pytest -r requirements.txt || return 1
    fi
    if [ $test = 1 ]; then .venv/bin/python -m pytest -q -p no:cacheprovider tests || return 1; fi
  fi
  if [ -e package.json ]; then
    if [ $setup = 1 ]; then npm ci || return 1; fi
    if [ $test = 1 ]; then npm test || return 1; fi
  fi
}

failed=()
for name in "${names[@]}"; do
  echo "== $name"
  (check "$name") || failed+=("$name")
done
[ ${#failed[@]} -eq 0 ] || { echo "FAILED: ${failed[*]}"; exit 1; }
