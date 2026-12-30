# Sandbox image: one container from this image = one coding job.
FROM node:24-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates curl jq ripgrep build-essential \
      python3 python3-venv python3-pip python3-pytest \
 && rm -rf /var/lib/apt/lists/*
COPY opencode /usr/local/bin/opencode
COPY opencode.jsonc /home/node/.config/opencode/opencode.jsonc
COPY run-task.sh /usr/local/bin/run-task
RUN chmod 755 /usr/local/bin/opencode /usr/local/bin/run-task \
 && mkdir -p /workspace && chown -R node:node /workspace /home/node
# Never root inside the sandbox (this user is uid 1000).
USER node
WORKDIR /workspace
ENTRYPOINT ["run-task"]
