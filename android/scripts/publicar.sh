#!/bin/bash
# Publica una versión nueva en la PC de las cámaras: los teléfonos la bajan (con su sesión) e instalan solos.
# Antes: instalar allá los cambios de la interfaz, y subir versionCode y versionName en app/build.gradle.kts.
set -euo pipefail
cd "$(dirname "$0")/.."
PC=$(sed -n "s/^pc=//p" "$HOME/.android-keys/aicam.properties")
CODE=$(grep -oP 'versionCode = \K[0-9]+' app/build.gradle.kts)
NAME=$(grep -oP 'versionName = "\K[^"]+' app/build.gradle.kts)
grep -q '^direccion=https://' "$HOME/.android-keys/aicam.properties" || { echo "Falta la clave permanente o la dirección"; exit 1; }
export JAVA_HOME="${JAVA_HOME:-/opt/android-studio/jbr}"
scripts/interfaz.sh
./gradlew assembleRelease -q
APK=app/build/outputs/apk/release/app-release.apk
cmp <(unzip -p "$APK" assets/interfaz/indice.json) app/src/main/assets/interfaz/indice.json || { echo "La interfaz quedó vieja adentro de la aplicación"; exit 1; }
cp "$APK" "$HOME/Escritorio/AIcam.apk"
D=/opt/aicam/avisos-datos/app
ssh "$PC" "sudo mkdir -p $D && sudo tee $D/AIcam-$CODE.apk >/dev/null && sudo cp $D/AIcam-$CODE.apk $D/AIcam.apk" < "$APK"
# al final: recién ahí la ven los teléfonos
printf '{"versionCode": %s, "versionName": "%s", "apk": "AIcam-%s.apk"}\n' "$CODE" "$NAME" "$CODE" | ssh "$PC" "sudo tee $D/version.json >/dev/null"
echo "Publicada la versión $NAME (código $CODE)"
