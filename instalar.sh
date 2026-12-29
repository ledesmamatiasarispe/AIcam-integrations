#!/bin/bash
# Instala o actualiza el sistema de cámaras en Debian. Se puede correr las veces que haga falta.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[ -e /dev/dri/renderD128 ] || { echo "Falta la placa de video (/dev/dri/renderD128): hace falta una AMD o Intel." >&2; exit 1; }
command -v docker >/dev/null && docker compose version >/dev/null 2>&1 || { sudo apt-get update -qq; sudo apt-get install -y docker.io docker-compose; }

touch .env; chmod 600 .env  # direcciones y claves de las cámaras: las escribe agregar.py
if ! grep -q ^DIRECCION= .env && nombre=$(tailscale status --json 2>/dev/null | grep -m1 -oP '"DNSName": "\K[^"]+(?=\.")'); then echo "DIRECCION=https://$nombre" >> .env; fi
mkdir -p grabaciones/aicam avisos-datos/mirada config/model_cache
[ -f config/model_cache/yolov9-s-320.onnx ] || { echo "Falta el modelo que reconoce personas: config/model_cache/yolov9-s-320.onnx (ver README)." >&2; exit 1; }
[ -f avisos-datos/camaras.json ] || echo "Todavía no hay cámaras: se agregan con sudo python3 avisos/agregar.py"
sudo docker build -q -t aicam imagen
sudo docker compose up -d --force-recreate --remove-orphans

if ! command -v tailscale >/dev/null; then echo "Sin Tailscale: la página solo se ve en este equipo, en http://127.0.0.1:8971"
elif ! sudo tailscale serve status | grep -q 8971; then sudo timeout 30 tailscale serve --bg 8971; sudo timeout 30 tailscale serve --bg --set-path=/avisos 8972; fi  # si ya está publicada no se toca
sudo test -f avisos-datos/ingreso/usuarios.json || echo "Para crear tu usuario: sudo docker exec avisos python /app/ingreso.py clave TU_USUARIO"
echo "Listo."
