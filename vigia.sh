#!/bin/bash
# Se corre en OTRA computadora, siempre prendida y en otra red: avisa si el sistema de cámaras se calla.
# Uso: ./vigia.sh https://DIRECCION-DE-LA-PAGINA    (pide el canal de ntfy, que no queda escrito en la pantalla)
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[ $# = 1 ] || { echo "Falta la dirección de la página." >&2; exit 1; }
read -rsp "Canal de ntfy: " canal; echo
mkdir -p ~/.config/systemd/user ~/.local/share/aicam-vigia
install -m644 avisos/vigia.py ~/.local/share/aicam-vigia/vigia.py
(umask 077; CANAL="$canal" python3 -c 'import json, os, sys; json.dump({"direccion": sys.argv[1].rstrip("/"), "canal": os.environ["CANAL"]}, open(os.path.expanduser("~/.config/aicam-vigia.json"), "w"))' "$1")
chmod 600 ~/.config/aicam-vigia.json
cat > ~/.config/systemd/user/aicam-vigia.service <<'S'
[Unit]
Description=Avisa si el sistema de cámaras deja de dar señales

[Service]
ExecStart=/usr/bin/python3 %h/.local/share/aicam-vigia/vigia.py
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
S
systemctl --user daemon-reload
systemctl --user enable aicam-vigia.service
systemctl --user restart aicam-vigia.service
echo "Listo. Para que ande sin iniciar sesión: sudo loginctl enable-linger $USER"
