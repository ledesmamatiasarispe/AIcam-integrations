#!/bin/bash
# Instala o actualiza el sistema de cámaras en Debian. Se puede correr las veces que haga falta.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
[ -e /dev/dri/renderD128 ] || { echo "Falta la placa de video (/dev/dri/renderD128): hace falta una AMD o Intel." >&2; exit 1; }
command -v docker >/dev/null && docker compose version >/dev/null 2>&1 || { sudo apt-get update -qq; sudo apt-get install -y docker.io docker-compose; }

# pide solo los datos que falten; las letras de la clave no se muestran
touch .env; chmod 600 .env
pedir() { grep -q "^$1=." .env && return; local v; read -r $3 -p "$2: " v; [ -n "$v" ] || { echo "Falta un dato." >&2; exit 1; }; printf '%s=%s\n' "$1" "$v" >> .env; }
pedir FRIGATE_CAM1_HOST "Dirección IP de la cámara" ""
pedir FRIGATE_RTSP_PASSWORD "Clave de la cámara (en EZVIZ, el código de la etiqueta)" "-s"
echo

mkdir -p grabaciones avisos-datos
[ -f config/config.yml ] || cp config/config.ejemplo.yml config/config.yml
# agrega a la página de Frigate el enlace a "Avisos y horarios"; se rehace en cada versión
imagen=$(sudo docker compose config --images | grep frigate)
sudo docker run --rm --entrypoint cat "$imagen" /opt/frigate/web/index.html | sed 's#</head>#<script src="/avisos/menu.js"></script></head>#' > frigate-index.html
grep -q avisos/menu.js frigate-index.html || { echo "No se pudo agregar el enlace a Frigate." >&2; exit 1; }
sudo docker compose up -d
sudo docker compose restart avisos  # toma los cambios de avisos.py al actualizar
for _ in $(seq 60); do [ "$(sudo docker inspect -f '{{.State.Health.Status}}' frigate)" = healthy ] && break; sleep 3; done
[ "$(sudo docker inspect -f '{{.State.Health.Status}}' frigate)" = healthy ] || { echo "Frigate no arrancó. Ver: sudo docker logs frigate" >&2; exit 1; }

if command -v tailscale >/dev/null; then sudo timeout 30 tailscale serve --bg 8971; sudo timeout 30 tailscale serve --bg --set-path=/avisos 8972; else echo "Sin Tailscale: la página solo se ve en este equipo, en http://127.0.0.1:8971"; fi
echo "Listo. La primera vez, la clave del usuario admin está en: sudo docker logs frigate | grep Password"
