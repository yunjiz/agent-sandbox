#!/bin/bash
# Runs the dispatcher in the background and starts it whenever you log in.
# To undo: systemctl --user disable --now agent-dispatcher
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/.config/systemd/user
sed "s#@DIR@#$PWD#g" agent-dispatcher.service.in > ~/.config/systemd/user/agent-dispatcher.service
systemctl --user daemon-reload
systemctl --user enable agent-dispatcher
systemctl --user restart agent-dispatcher
systemctl --user --no-pager status agent-dispatcher
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
  echo
  echo "It starts when you log in. To let it start with the computer, so that jobs go on after a power cut, run:"
  echo "  sudo loginctl enable-linger $USER"
fi
