#!/bin/bash
# Runs the dispatcher in the background and starts it whenever you log in.
# To start it at boot without logging in, also run: sudo loginctl enable-linger $USER
# To undo: systemctl --user disable --now agent-dispatcher
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/.config/systemd/user
sed "s#@DIR@#$PWD#g" agent-dispatcher.service.in > ~/.config/systemd/user/agent-dispatcher.service
systemctl --user daemon-reload
systemctl --user enable agent-dispatcher
systemctl --user restart agent-dispatcher
systemctl --user --no-pager status agent-dispatcher
