# The real sandbox image with OpenCode replaced by a scripted stand-in.
ARG BASE=agent-sandbox:latest
FROM ${BASE}
COPY --chmod=755 opencode /usr/local/bin/opencode
