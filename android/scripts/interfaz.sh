#!/bin/bash
# Trae a la aplicación los archivos fijos de la interfaz, tal como los entrega hoy la PC de las cámaras.
set -euo pipefail
cd "$(dirname "$0")/../app/src/main"
rm -rf assets/interfaz && mkdir -p assets/interfaz
PC=$(sed -n "s/^pc=//p" "$HOME/.android-keys/aicam.properties")
ssh "$PC" 'sudo docker exec -i avisos python -' <<'P' | tar xzm -C assets/interfaz  # m: con la fecha de ahora, si no Gradle no ve que cambiaron
import io, json, sys, tarfile
sys.path.insert(0, "/app")
import avisos
t, indice = tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz"), {}
def poner(nombre, b):
    i = tarfile.TarInfo(nombre); i.size = len(b); t.addfile(i, io.BytesIO(b))
for ruta, b in avisos.interfaz().items():
    indice[ruta] = ruta.split("?")[0].rsplit("/", 1)[1]
    poner(indice[ruta], b)
poner("indice.json", json.dumps(indice).encode())
t.close()
P
[ "$(ls assets/interfaz | wc -l)" -gt 10 ] || { echo "No llegó la interfaz"; exit 1; }
