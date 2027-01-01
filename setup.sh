#!/bin/bash
# Builds the image, the isolated networks and the three proxies. Safe to re-run while no job is running:
# replacing the proxies cuts running agents off from the model. --force does it anyway.
set -euo pipefail
cd "$(dirname "$0")"
busy=$(docker ps --format '{{.Names}}' --filter name='^agent-job-')
if [ -n "$busy" ] && [ "${1:-}" != --force ]; then
  echo "These jobs are running, and would lose their connection to the model:" >&2
  echo "$busy" >&2
  echo "Use ./update.sh, which waits for them, or ./setup.sh --force." >&2
  exit 1
fi
cp "${OPENCODE_BIN:-$HOME/.opencode/bin/opencode}" image/opencode
[ "$(id -u)" -ge 1000 ] || { echo "run this as an ordinary user, not as root" >&2; exit 1; }
docker build -t agent-sandbox:latest --build-arg AGENT_UID="$(id -u)" image
# internal + isolated: no internet, and no route to the host itself.
# agent-net reaches the model and packages; agent-check-net only packages.
for net in agent-net agent-check-net; do
  docker network inspect $net >/dev/null 2>&1 || docker network create --internal \
    -o com.docker.network.bridge.gateway_mode_ipv4=isolated $net
done
docker network inspect agent-egress >/dev/null 2>&1 || docker network create agent-egress
docker rm -f agent-llm-proxy >/dev/null 2>&1 || true
docker create --name agent-llm-proxy --restart unless-stopped --memory 128m \
  --add-host host.docker.internal:host-gateway \
  -v "$PWD/proxy/llm.conf:/etc/nginx/nginx.conf:ro" nginx:alpine >/dev/null
docker network connect --alias llm agent-net agent-llm-proxy
docker start agent-llm-proxy

docker rm -f agent-package-proxy >/dev/null 2>&1 || true
docker create --name agent-package-proxy --restart unless-stopped --memory 512m \
  --network agent-egress --log-opt max-size=10m --log-opt max-file=3 \
  -v "$PWD/proxy/packages.conf:/etc/nginx/nginx.conf:ro" \
  -v agent-package-cache:/cache nginx:alpine >/dev/null
for net in agent-net agent-check-net; do
  docker network connect --alias npm-registry --alias pypi --alias maven --alias goproxy --alias crates $net agent-package-proxy
done
docker start agent-package-proxy

# Only on agent-net: re-testing a result never gets internet access.
mkdir -p data/internet/{policy,log} && chmod 700 data
docker rm -f agent-internet-proxy >/dev/null 2>&1 || true
docker create --name agent-internet-proxy --restart unless-stopped --init \
  --memory 256m --pids-limit 64 --cap-drop ALL --security-opt no-new-privileges --read-only \
  --user "$(id -u):$(id -g)" --network agent-egress \
  -v "$PWD/proxy/internet.py:/internet.py:ro" \
  -v "$PWD/data/internet/policy:/state/policy:ro" -v "$PWD/data/internet/log:/state/log" \
  python:3.13-alpine python -u /internet.py /state >/dev/null
docker network connect --alias internet agent-net agent-internet-proxy
docker start agent-internet-proxy

# Throwaway repos with failing tests, for trying things out.
for name in durations slugs; do
  repo=examples/$name
  [ -e $repo ] && continue
  mkdir -p examples && cp -r example-src/$name $repo
  git -C $repo init -q -b main
  git -C $repo add -A
  git -C $repo -c user.name=example -c user.email=example@example.invalid commit -q -m "Example with failing tests"
done
