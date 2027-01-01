# Sandbox image: one container from this image = one coding job.
FROM node:24-bookworm-slim
# The sandbox's user gets the same id as yours, so that it can write its results.
ARG AGENT_UID=1000
RUN [ "$AGENT_UID" -ge 1000 ] && usermod -u "$AGENT_UID" node
RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates curl jq ripgrep build-essential \
      python3 python3-venv python3-pip python3-pytest \
 && rm -rf /var/lib/apt/lists/*
COPY opencode /usr/local/bin/opencode
COPY opencode.jsonc /home/node/.config/opencode/opencode.jsonc
COPY instructions.md /usr/local/share/agent-instructions.md
COPY web.md /usr/local/share/agent-web.md
COPY ask.md /usr/local/share/agent-ask.md
COPY plan.md /usr/local/share/agent-plan.md
COPY review.md /usr/local/share/agent-review.md
COPY review-check.md /usr/local/share/agent-review-check.md
COPY run-task.sh /usr/local/bin/run-task
COPY run-review.sh /usr/local/bin/run-review
RUN chmod 755 /usr/local/bin/opencode /usr/local/bin/run-task /usr/local/bin/run-review \
 && mkdir -p /workspace && chown -R node:node /workspace /home/node
# npm and pip use the read-only mirrors (proxy/packages.conf). npm also skips
# releases younger than 3 days, since hijacked packages are usually caught by then.
ENV npm_config_registry=http://npm-registry/ npm_config_audit=false npm_config_fund=false \
    npm_config_update_notifier=false npm_config_min_release_age=3 \
    PIP_INDEX_URL=http://pypi/simple/ PIP_TRUSTED_HOST=pypi \
    PIP_BREAK_SYSTEM_PACKAGES=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/home/node/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# OpenCode's own background requests are not the agent's, so keep them out of the site log.
ENV OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_AUTOUPDATE=1
# Never root inside the sandbox.
USER node
WORKDIR /workspace
ENTRYPOINT ["run-task"]
