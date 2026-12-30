# AIcam-integrations

Sistema para monitorear cámaras con inteligencia artificial, en una PC propia.
Es una aplicación propia: graba, reconoce personas, animales y vehículos, mueve las cámaras sola y no manda el video a ninguna nube.

## Qué necesita

- Una PC con Debian 13 y placa de video AMD o Intel (la integrada sirve).
- Una cámara que ofrezca video por RTSP. Para que se mueva sola, también ONVIF.
- Opcional: [Tailscale](https://tailscale.com) para verla desde afuera sin abrir puertos.

## Instalar

Primero, una sola vez, el modelo que reconoce personas (YOLOv9-s; tarda y baja varios GB):

    git clone https://github.com/ledesmamatiasarispe/AIcam-integrations.git
    cd AIcam-integrations
    sudo docker build -t modelo imagen/modelo
    mkdir -p config/model_cache
    sudo docker run --rm -v "$PWD/config/model_cache:/afuera" modelo cp /sal/yolov9-s-320.onnx /afuera/

Después:

    ./instalar.sh
    sudo docker exec avisos python /app/ingreso.py clave TU_USUARIO
    sudo python3 avisos/agregar.py

Lo segundo crea el usuario y muestra su clave. Lo tercero agrega una cámara.
Para actualizar: `git pull` y otra vez `./instalar.sh`.

## Qué hay en cada lugar

- `instalar.sh`: instala y actualiza.
- `docker-compose.yml` e `imagen/`: cómo corre.
- `avisos/motor.py`: recibe las cámaras, detecta, reconoce caras, graba y guarda el historial.
- `avisos/avisos.py`: la página web y los avisos. `ingreso.py` cuida la entrada; `marco.py` y `paginas.py` arman las páginas.
- `avisos/ronda.py`: mueve las cámaras. En Avisos y horarios se elige si recorren, si quedan quietas y giran solo por una persona, o si no giran solas. El lugar donde quedan quietas está en `avisos-datos/ronda/<cámara>/casa.json`. `opinion.py`: revisa si lo detectado es de verdad una persona.
- `avisos/dvrip.py`: mueve las cámaras Xiongmai (aplicación iCSee) que no hablan ONVIF, por el puerto 34567. En la aplicación, el usuario y la clave están en "Conexión NVR/PC". El video de esas también va por ahí.
- `avisos/mirada.py`: segunda mirada con un modelo más grande (RF-DETR medium), en la placa de video. Lo baja solo la primera vez. Decide si una persona es de verdad mirando la imagen entera, busca animales donde hubo movimiento y cada 8 segundos recorre cada cámara buscando personas, se mueva algo o no. Si se cae, el resto sigue igual.
- `avisos/buscar.py`: buscar escribiendo, en castellano (SigLIP 2, corre en el procesador y se baja solo la primera vez, unos 700 MB).
- `.env`, `avisos-datos/` y `grabaciones/`: direcciones, claves, datos y videos de ese equipo. No se suben.
- `debian-automatico/`: instala Debian solo, al lado de Windows y sin pendrive.

## Cuánto guarda

Todo el video 3 días, lo que tuvo movimiento fuera de lo habitual 7 días (un árbol que se mueve seguido deja de contar solo; se recuerda un día desde la última vez, aunque se reinicie, y si lo podan se olvida; en Ajustes, "Movimiento que se ignora", se ve pintado de verde y se puede apagar en cada cámara), y las personas y autos detectados 30 días.

## Avisos fuera de horario

`avisos/` manda un aviso al teléfono cuando hay una persona fuera del horario permitido.
Los horarios se cambian en Ajustes, "Avisos y horarios"; los días de grabación, la sensibilidad y qué se reconoce, en "Grabación y detección".
Los avisos llegan a la aplicación propia para Android, directo desde la PC de las cámaras. También salen por [ntfy](https://ntfy.sh), que es opcional: hay que instalarla y suscribirse al canal que muestra esa página. Por ntfy.sh pasa solo el texto, sin imágenes.
Pruebas: `python3 avisos/avisos.py probar`, igual con `motor.py`, `paginas.py`, `aprender.py`, `ensenar.py`, `ingreso.py`, `agregar.py`, `ronda.py`, `opinion.py`, `mirada.py`, `buscar.py`, `oido.py`, `vigia.py`, `pisos.py`, `presencia.py`, `dvrip.py` y `puente_onvif.py`; `entorno.py` y `panorama.py` sin nada más.

## Lugares del piso

En Ajustes, "Lugares del piso" (`/avisos/zonas`), se pinta sobre la imagen qué es cada parte del piso: restringido, público o los lugares que se agreguen, con su color y con cuándo puede haber gente. También se puede hacer sin dibujar, con números o donde está parada una persona.
Cuenta dónde pisa la persona, tres miradas seguidas. Si ahí no puede haber gente a esa hora y la segunda mirada confirma que es una persona, avisa. En lo que no está pintado vale el horario general. En las cámaras que giran se pinta sobre la imagen del entorno, que se puede girar para que quede en el centro lo que interesa. Si no se sabe hacia dónde mira la cámara, vale el horario general. Lo hace `avisos/pisos.py`.

En cada lugar se puede elegir además:

- Qué hace con «Estoy en casa» y con «Me voy»: avisar siempre, no avisar nada, o lo mismo que según los horarios. De entrada, los restringidos avisan siempre, los que tienen horario se callan en casa y avisan al salir, y en los públicos no cambia nada.
- Avisar si alguien se queda más de un rato, de 30 segundos a 10 minutos. Vale a cualquier hora, también en los públicos.
- Avisar si un auto o una moto se detiene más de un rato. Los que ya estaban estacionados no cuentan. Los camiones no se miran.
- No avisar por caras conocidas. Los avisos de ese lugar esperan 10 segundos por si la cara se reconoce.
- El nivel de alerta: silencioso, normal, fuerte, o con confirmación. Este último se repite cada minuto, hasta 15 veces, hasta que alguien toca Confirmar en la detección. Cada lugar tiene su propia pausa: el aviso de uno no calla el de otro, y confirmarlo la termina.

- La advertencia por el parlante de la cámara, apagada en todos: «este lugar está siendo grabado» o «es propiedad privada». Suena cuando sale un aviso por una persona en ese lugar, en las cámaras que tienen parlante. Son `avisos/voz-*.ogg`.

Si a alguien se lo deja de ver 8 segundos, la cuenta empieza de nuevo. En Estadísticas está cuántas personas se vieron en cada lugar por día.

## Cámara que deja de grabar

Si una cámara pasa 5 minutos sin verse o sin grabar llega un aviso, a cualquier hora, y otro cuando vuelve. Se apaga en "Avisos y horarios". Lo anotado queda en `avisos-datos/caidas.json`; las que nunca avisan están en `SIN_CAIDAS`, en `avisos/avisos.py`.

## Buscar y avisar por descripción

En Historial se busca escribiendo, por ejemplo «auto rojo». En Ajustes, "Avisarme si aparece", llega un aviso cuando se ve algo parecido a lo escrito, a cualquier hora. Es aproximado: puede escaparse o equivocarse.
En Grabaciones, "Buscar movimiento" muestra cuándo se movió algo en una parte de la imagen, solo en cámaras que no giran.
El área se dibuja sobre la imagen o se escribe con números de 0 a 100. Cada momento trae el antes y el después, y dice si el lugar quedó distinto (sirve para saber si pusieron o se llevaron algo).

El Historial y la página de cada cámara tienen una línea de tiempo del día con movimientos y alertas, y un punto por cada cosa que no es alerta, también contada en palabras hora por hora.

En Ajustes, "Avisos en este aparato" manda los avisos directo al navegador, sin instalar nada. En iPhone hay que agregar antes la página a la pantalla de inicio.

## Si el sistema se calla

Si se corta la luz o internet, o falla la PC, esta no puede avisar. En otra computadora, siempre prendida y en otra red, se corre `./vigia.sh DIRECCION`: mira cada minuto y avisa por ntfy a los 5 minutos sin señales, y cuando vuelven. Si es esa computadora la que se quedó sin red, no avisa.
Las personas que se vieron mientras no había internet se cuentan todas juntas en un aviso, al volver.
Con `DIRECCION=https://…` en `.env`, tocar un aviso de ntfy abre lo que pasó (igual pide el ingreso). Esa dirección pasa por el servidor de ntfy.

## Aplicación para Android

Está en `android/`. Muestra las mismas páginas, con todo lo fijo (estilos, letra, dibujos y programas) adentro, y guarda las fotos de las detecciones viejas: del servidor baja solo lo que cambia. Se descarga desde Cuenta y se actualiza sola; las dos cosas piden haber ingresado. Recibe los avisos con la aplicación cerrada (Ajustes, "Avisos en este aparato"): queda conectada a la PC, con una notificación fija, y muestra cada nivel con su propio sonido. Los que piden confirmación traen el botón. Si la PC no contesta por 5 minutos y el teléfono tiene internet, también avisa.

Cada archivo fijo lleva su versión en la dirección (`?v=`, sale del contenido). Si la PC tiene uno más nuevo que la aplicación, se baja solo ese.

Para publicar: instalar primero los cambios de la web, subir `versionCode` en `android/app/build.gradle.kts` y correr `android/scripts/publicar.sh`. La clave de firma, la dirección de las cámaras (`direccion=`) y cómo entrar a la PC (`pc=`) están en `~/.android-keys/aicam.properties`, fuera del repositorio.

## Personas

En Ajustes, "Quiénes pueden entrar" (`/personas`) se agrega a otra gente, con permiso para todo o para solo mirar. Lo que puede quien solo mira está en `MIRAR` y `MIRAR_MOTOR`, en `avisos/avisos.py`: una ruta que no figura ahí se le niega.
Si alguien con permiso para todo se queda afuera, `ingreso.py clave USUARIO` le hace una clave nueva, o crea un usuario nuevo con permiso para todo.

## Modos

En la portada: según los horarios, "Estoy en casa" (no avisa, y a las 12 horas vuelve solo) y "Me voy" (avisa a cualquier hora). "Mostrar recuadros en lo que ve la IA" marca sobre cada foto lo que se detecta; cada aparato recuerda cómo quedó.

### Modo casa automático

En Ajustes, "Modo casa automático" (`/avisos/presencia`), apagado de entrada. Pasa a "Estoy en casa" cuando el teléfono de alguien está cerca **y** una cámara le reconoce la cara; las dos cosas, y la cara después de llegar. Cuando se fueron todos los que participan, pone "Me voy" o vuelve a los horarios. Cada uno lo configura en la aplicación, desde Cuenta: el lugar de la casa queda en el teléfono, y a la PC le llega solo si está cerca o lejos. Las cámaras que no son de la casa se marcan ahí y siguen siempre los horarios. Lo hace `avisos/presencia.py`.

## Copias de la configuración

Cada teléfono con los avisos prendidos y permiso para todo guarda las últimas 10 copias, y desde Ajustes, "Copias de la configuración", se puede restaurar una. No llevan claves, el canal de ntfy, caras, fotos ni videos. Lo de antes de restaurar queda en `avisos-datos/perfil-antes.json`.

## Sonidos

Reconoce gritos, vidrios rotos, alarmas, explosiones, ladridos y gente hablando (`avisos/oido.py`, modelo YAMNet) y los anota. De las voces solo sabe que hay, no lo que dicen; las muy bajitas no cuentan (`VOLUMEN`), porque el ruido de fondo y los pájaros se les parecen. Son alertas las personas, los disparos o explosiones, los vidrios, los gritos y las voces (`ALERTAS`); lo demás queda como un punto en la línea de tiempo y se ve en el Historial eligiendo "Todo". Los que además avisan al teléfono se eligen en "Avisos y horarios". Depende del micrófono de la cámara.

### Un teléfono como cámara

En la aplicación para Android, Ajustes, "Usar este teléfono como cámara": deja un teléfono fijo transmitiendo imagen y sonido por la misma dirección de la página, con la sesión de quien ingresó (hace falta permiso para todo) y sin instalar nada más. Sigue con la pantalla apagada y se reconecta solo. Necesita en `camaras.json` una cámara con `"modelo": "telefono"`, por ejemplo `"camara5": {"titulo": "Teléfono", "modelo": "telefono"}`: un solo teléfono por vez. Si se apaga desde la aplicación no cuenta como falla.

## Hablar por la cámara

En la página de una cámara con parlante, "Empezar a hablar" graba un mensaje de hasta 30 segundos con el micrófono del teléfono o la PC y lo pasa por la cámara. Solo para quien tiene permiso para todo.
El audio se borra al terminar y no se anota lo que se dijo; si la cámara graba sonido, puede oírse en la grabación. Qué modelos pueden, y por dónde, está en `habla`, en `avisos/modelos.json`; `"habla": null` en `camaras.json` lo apaga en una cámara.

## Opciones de una sola cámara
En `camaras.json`, `"sonido": false` graba esa cámara muda (el sonido no se pide) y `"avisa": false` hace que no mande avisos al teléfono. `"tope_gb": 10` borra lo más viejo de esa cámara cuando pasa los 10 GB, salvo lo guardado para siempre. Una cámara que está en otra red puede llegar por Tailscale, con una PC de esa red que reenvíe el puerto 554.

## Visto, filtros y video acelerado
- Lo que nadie abrió figura como "Sin ver". Se marca al abrirlo, o todo junto desde el Historial. Es compartido entre los usuarios.
- El Historial se filtra por cámara, tipo, persona reconocida, zona, día y franja horaria (de 22:00 a 06:00 cruza la medianoche).
- En Grabaciones, "Velocidad" arma 1, 4 o 12 horas en hasta 2 minutos. Muestra una imagen cada 10 segundos (cada 30 en 12 horas).

## Guardar para siempre y falsas alarmas

Desde una detección o desde Grabaciones se puede guardar un video para que no se borre nunca. Desde una detección también se contesta si acertó (ver "Enseñarle").

Cada entrada del Historial dice por qué se guardó y hasta cuándo se conserva. En `/estadisticas`, desde el Historial, están las cuentas por día, hora y cámara.

Los casos (`/casos`, desde el Historial) juntan lo guardado de un mismo hecho, de todas las cámaras, con nombre y notas. Se descargan enteros en un .zip, hasta 100 videos o 2 GB. Sacar algo de un caso, o borrar el caso, no borra los videos.

## Enseñarle

No se reentrena ningún modelo: se guardan ejemplos marcados por personas en `avisos-datos/aprendido.db` y lo nuevo se compara con ellos (`avisos/aprender.py`; las páginas están en `ensenar.py`). Cada ejemplo vale solo para su cámara. Lo que el sistema descarta solo se guarda aparte y nunca pisa lo que contestó una persona.

- **Si acertó:** en cada detección, o de a una en "Repaso" (`/repaso`), que empieza por las que avisaron y las más dudosas. Las falsas hacen que CLIP y RF-DETR pidan más seguridad ante algo casi igual, con tope: si uno de los dos está seguro de que es una persona, sigue siendo una persona. Los aciertos frenan a las falsas parecidas; si se contradicen, no cambia nada. En los sonidos, tres falsas de ladridos o de alarma piden más seguridad para avisar; con gritos, vidrios y explosiones no cambia nada.
- **Cosas con nombre:** en un animal o una cosa, "Esto es…". Con tres ejemplos en esa cámara, lo muy parecido sale con ese nombre. A las personas las reconoce solo "Caras conocidas".
- **Estados de un lugar** (`/lugares`): por ejemplo, si un portón está abierto o cerrado. Hacen falta tres ejemplos de cada estado, y otros tres de noche. Un cambio cuenta si se repite en tres miradas seguidas, una cada 15 segundos. Ante la duda dice que no sabe, y no avisa. En las cámaras que giran contesta solo cuando están quietas en el mismo lugar donde se les enseñó.
- Todo se ve, se corrige y se borra en "Lo que le enseñaste" (`/aprendido`) y en la página de cada lugar. `sudo docker exec ronda python /app/opinion.py medir` cuenta, con las fotos guardadas, qué cambia lo aprendido.

## Lo que ve la IA

En Ajustes, "Lo que ve la IA" (`/avisos/ia`) muestra la cámara en vivo con los recuadros de la detección, y lo mismo escrito para lector de pantalla.

## Caras

El reconocimiento de caras corre en la misma PC. Se prende en "Grabación y detección" y las personas se cargan en "Caras conocidas" (`/avisos/caras`).
Cargar solo a quien dio permiso. Los recortes de caras sin nombre se borran a los 30 días.
No hace falta subir fotos: con ponerle nombre a una detección de persona ("¿Quién es?") o a una cara sin nombre se crea el perfil, y las otras caras sin nombre que se parecen mucho toman el mismo. Lo sumado solo no sirve para sumar más.

## Agregar otra cámara

En la PC de las cámaras, dentro de la carpeta del proyecto:

    sudo python3 avisos/agregar.py

Pide dirección, usuario, clave y nombre. Reconoce el modelo y aplica su configuración general (`avisos/modelos.json`).
Si el modelo es nuevo, mide solo la velocidad de giro y el lente al sacar la primera imagen del entorno, y lo guarda para las próximas de ese modelo.
Después falta elegir adónde apunta, o qué áreas patrulla, en "Cámaras que giran" (`/avisos/rondas`).

## Cámaras quietas

Si en Avisos y horarios se eligió que queden quietas, no hay áreas: en "Cámaras que giran" se lleva un recuadro del tamaño de lo que ve la cámara sobre la imagen del entorno, y la cámara apunta ahí. Desde ahí puede seguir a una persona por todo el entorno, y después vuelve.

## Rondas

El orden de las paradas, el tiempo en cada una y la hora de las imágenes de control se eligen al azar, para que nadie pueda aprenderse la rutina.
