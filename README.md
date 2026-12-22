# AIcam-integrations

Sistema para monitorear cámaras con inteligencia artificial, en una PC propia.
Usa [Frigate](https://frigate.video): graba, reconoce personas y autos, y no manda el video a ninguna nube.

## Qué necesita

- Una PC con Debian 13 y placa de video AMD o Intel (la integrada sirve).
- Una cámara que ofrezca video por RTSP. Probado con una EZVIZ C6N.
- Opcional: [Tailscale](https://tailscale.com) para verla desde afuera sin abrir puertos.

## Instalar

    git clone https://github.com/ledesmamatiasarispe/AIcam-integrations.git
    cd AIcam-integrations
    ./instalar.sh

Pide la dirección y la clave de la cámara y deja todo andando.
Para actualizar: `git pull` y otra vez `./instalar.sh`.

## Qué hay en cada lugar

- `instalar.sh`: instala y actualiza.
- `docker-compose.yml`: cómo corre Frigate.
- `config/config.ejemplo.yml`: configuración inicial. Cada equipo usa su copia, `config/config.yml`, que no se sube.
- `.env`: direcciones y claves de ese equipo. No se sube.
- `grabaciones/`: los videos. No se suben.
- `debian-automatico/`: instala Debian solo, al lado de Windows y sin pendrive.

## Cuánto guarda

Todo el video 3 días, lo que tuvo movimiento 7 días, y las personas y autos detectados 30 días.

## Avisos fuera de horario

`avisos/` manda un aviso al teléfono cuando hay una persona fuera del horario permitido.
Los horarios, los días de grabación y la sensibilidad se cambian en "Avisos y horarios", un enlace dentro de la página de Frigate (`/avisos/`). Usa el mismo ingreso que Frigate y necesita Tailscale.
Los avisos llegan por la aplicación [ntfy](https://ntfy.sh): hay que instalarla y suscribirse al canal que muestra esa página. Por ntfy.sh pasa solo el texto, sin imágenes.
Prueba: `python3 avisos/avisos.py probar`.

## Lo que ve la IA

El enlace "Lo que ve la IA" (`/avisos/ia`) muestra la cámara en vivo con los recuadros de la detección, y lo mismo escrito para lector de pantalla.

## Caras

Usa el reconocimiento de caras de Frigate, que corre en la misma PC. Viene apagado: se prende en "Avisos y horarios" y las personas se cargan en "Caras" (`/avisos/caras`).
Cargar solo a quien dio permiso. Los recortes de caras sin nombre se borran a los 30 días.

## Agregar otra cámara

En `config/config.yml`, copiar los bloques `camara1` con otro nombre, y sumar su dirección y su clave al `.env` con nombres que empiecen con `FRIGATE_`.
La dirección `ch1/main` es de EZVIZ y Hikvision; en otras marcas cambia.
