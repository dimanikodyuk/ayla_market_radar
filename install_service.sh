#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd -P)"
USER_NAME="$(id -un)"
if [[ "$USER_NAME" == root ]]; then echo "Run as normal user, not root."; exit 1; fi
if [[ "$ROOT" =~ [[:space:]] ]]; then echo "Choose a path without spaces."; exit 1; fi
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
[[ -e config.json ]] || cp config.example.json config.json
sudo tee /etc/systemd/system/ayla-market-radar.service >/dev/null <<EOF
[Unit]
Description=Ayla Market Radar 1.0
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$ROOT
ExecStart=$ROOT/.venv/bin/python $ROOT/run_server.py
Restart=on-failure
RestartSec=10
TimeoutStopSec=25
Environment=PYTHONUNBUFFERED=1
Nice=5
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now ayla-market-radar
sudo systemctl status ayla-market-radar --no-pager
