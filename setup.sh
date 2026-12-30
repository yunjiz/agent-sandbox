#!/bin/bash
# Builds the image, the isolated network and the model proxy. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"
cp "${OPENCODE_BIN:-$HOME/.opencode/bin/opencode}" image/opencode
docker build -t agent-sandbox:latest image
# internal + isolated: no internet, and no route to the host itself.
docker network inspect agent-net >/dev/null 2>&1 || docker network create --internal \
  -o com.docker.network.bridge.gateway_mode_ipv4=isolated agent-net
docker rm -f agent-llm-proxy >/dev/null 2>&1 || true
docker create --name agent-llm-proxy --restart unless-stopped --memory 128m \
  --add-host host.docker.internal:host-gateway \
  -v "$PWD/proxy/nginx.conf:/etc/nginx/nginx.conf:ro" nginx:alpine >/dev/null
docker network connect --alias llm agent-net agent-llm-proxy
docker start agent-llm-proxy

# A throwaway repo with failing tests, for trying things out.
if [ ! -e examples/durations ]; then
  mkdir -p examples && cp -r example-src examples/durations
  git -C examples/durations init -q -b main
  git -C examples/durations add -A
  git -C examples/durations -c user.name=example -c user.email=example@example.invalid commit -q -m "Buggy duration parser with failing tests"
fi
