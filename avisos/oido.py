"""Oído: reconoce gritos, vidrios rotos, alarmas, ladridos, explosiones y gente hablando en el sonido de las cámaras.
Uso: oido.py probar. Lo usa el motor. El modelo es YAMNet, de Google; corre en esta PC. De las voces solo sabe que hay: no entiende ni anota lo que se dice."""
import hashlib, os, subprocess, sys, time, zipfile

ORIGEN = "https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite"
HUELLA = "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf"
CARPETA = "/datos/oido"
SONIDOS = {  # nombre en el historial: (cómo se muestra, cómo se cuenta en un aviso, cómo lo llama el modelo)
    "grito": ("Grito", "un grito", ("Screaming", "Shout", "Yell", "Bellow")),
    "vidrio": ("Vidrio roto", "un vidrio roto", ("Shatter", "Breaking", "Smash, crash", "Glass")),
    "alarma": ("Alarma o sirena", "una alarma o sirena", ("Alarm", "Siren", "Civil defense siren", "Car alarm", "Smoke detector, smoke alarm", "Fire alarm", "Buzzer", "Police car (siren)", "Ambulance (siren)", "Fire engine, fire truck (siren)")),
    "disparo": ("Disparo o explosión", "un disparo o una explosión", ("Gunshot, gunfire", "Machine gun", "Fusillade", "Explosion", "Boom", "Fireworks", "Firecracker", "Artillery fire")),
    "ladrido": ("Ladridos", "ladridos", ("Bark", "Yip", "Howl", "Bow-wow", "Growling", "Dog")),
    "voces": ("Gente hablando", "gente hablando", ("Speech", "Child speech, kid speaking", "Conversation", "Narration, monologue")),
}
ALERTAS = ("person", "disparo", "vidrio", "grito", "voces")  # lo que el usuario quiere como alerta; el resto queda como un punto en la línea de tiempo
RITMO, VENTANA, PASO = 16000, 15600, 7800  # muestras por segundo, por mirada y entre miradas
CALLADO, NIVEL, SUBE = .001, .05, 20  # por debajo no hay nada que oír; hasta dónde se levanta el volumen, y cuánto como mucho
SEGURO = .5  # medido el 2026-12-29 con grabaciones ajenas sobre el ruido del patio: a volumen medio oye 9 de 10 ladridos, 9 de 10 alarmas, 8 de 10 explosiones y la mitad de los vidrios
INSISTE, RATO = {"alarma": 4, "voces": 6}, 10  # cuántas miradas tiene que oírse en esos segundos para creerle: un pájaro o el bip de un auto duran un instante
VOLUMEN = {"voces": .003}  # lo mínimo que tiene que sonar de verdad: al levantarle el volumen a un ruido casi inaudible, el soplido y los pájaros le parecían voces (queja del usuario, 2026-12-29)
HUECO, PAUSA = 30, {"voces": 120}  # segundos sin oírlo para darlo por terminado; una charla tiene pausas


class Modelo:
    def __init__(s):
        import openvino
        ruta = CARPETA + "/yamnet.tflite"
        if not os.path.exists(ruta):
            from urllib.request import urlopen
            with urlopen(ORIGEN, timeout=60) as r:
                b = r.read()
            if hashlib.sha256(b).hexdigest() != HUELLA:
                raise ValueError("el modelo de sonidos no es el archivo esperado")
            os.makedirs(CARPETA, exist_ok=True)
            with open(ruta + ".tmp", "wb") as f:
                f.write(b)
            os.replace(ruta + ".tmp", ruta)
        with zipfile.ZipFile(ruta) as z:
            nombres = z.read("yamnet_label_list.txt").decode().splitlines()
        s.cuales = {k: [nombres.index(n) for n in ns if n in nombres] for k, (_, _, ns) in SONIDOS.items()}
        s.red = openvino.Core().compile_model(ruta, "CPU", {"INFERENCE_NUM_THREADS": 1})

    def oir(s, onda):
        """onda: 15600 muestras de -1 a 1. Devuelve [(qué, seguridad)]."""
        import numpy as np
        onda = onda - onda.mean()
        fuerza = float(np.sqrt((onda ** 2).mean()))
        if fuerza < CALLADO:
            return []
        p = s.red(np.clip(onda * min(max(NIVEL / fuerza, 1), SUBE), -1, 1).astype(np.float32))[0][0]
        return [(k, float(max(p[i]))) for k, i in s.cuales.items() if max(p[i]) >= SEGURO and fuerza >= VOLUMEN.get(k, 0)]


def escuchar(modelo, fuente, entrada, alguno, sigue):
    """Escucha una cámara hasta que se corta. alguno(lista de (qué, seguridad), hora) se llama en cada mirada."""
    import numpy as np
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", *entrada, "-i", fuente, "-vn", "-ac", "1", "-ar", str(RITMO), "-f", "s16le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        onda = np.zeros(VENTANA, np.float32)
        while sigue() and len(b := p.stdout.read(PASO * 2)) == PASO * 2:
            onda = np.concatenate((onda[PASO:], np.frombuffer(b, np.int16).astype(np.float32) / 32768))
            alguno(modelo.oir(onda), time.time())
    finally:
        p.kill()
        p.wait()


class Sucesos:
    """Junta lo que se oye seguido en un solo suceso."""

    def __init__(s):
        s.abiertos, s.antes = {}, {}

    def pasar(s, oido, ahora):
        """Devuelve (los que empiezan, los que terminan): {qué, desde, visto, seguridad}."""
        nuevos = []
        for que, seguro in oido:
            if que in s.abiertos:
                o = s.abiertos[que]
                o.update(visto=ahora, seguridad=max(o["seguridad"], seguro))
            else:
                veces = s.antes[que] = [t for t in s.antes.get(que, []) if ahora - t < RATO] + [ahora]
                if len(veces) < INSISTE.get(que, 1):
                    continue
                s.abiertos[que] = {"que": que, "desde": veces[0] - VENTANA / RITMO, "visto": ahora, "seguridad": seguro}
                nuevos.append(s.abiertos[que])
        fin = [o for o in s.abiertos.values() if ahora - o["visto"] > PAUSA.get(o["que"], HUECO)]
        for o in fin:
            del s.abiertos[o["que"]]
        return nuevos, fin


def probar():
    s = Sucesos()
    a, b = s.pasar([("grito", .6)], 100)
    assert a[0]["que"] == "grito" and round(a[0]["desde"]) == 99 and not b
    assert s.pasar([("grito", .9), ("ladrido", .5)], 120)[0][0]["que"] == "ladrido" and a[0]["seguridad"] == .9
    assert s.pasar([("ladrido", .5)], 140) == ([], []) and s.pasar([], 151) == ([], a) and list(s.abiertos) == ["ladrido"]
    s = Sucesos()
    assert not any(s.pasar([("alarma", .9)], t)[0] for t in (0, .5, 1, 20, 40))  # suelta, no cuenta
    assert [len(s.pasar([("alarma", .9)], t)[0]) for t in (60, 61, 62, 63, 64)] == [0, 0, 0, 1, 0] and round(s.abiertos["alarma"]["desde"]) == 59
    s = Sucesos()
    assert [len(s.pasar([("voces", .6)], t)[0]) for t in (0, 1, 2, 3, 4, 5, 100)] == [0, 0, 0, 0, 0, 1, 0] and not s.pasar([], 219)[1] and s.pasar([], 221)[1]  # una charla con pausas es una sola
    import numpy as np
    m, fuerte = Modelo.__new__(Modelo), np.sin(np.arange(VENTANA)) * 2 ** .5
    m.cuales, m.red = {"voces": [0], "ladrido": [1]}, lambda x: [np.array([[.9, .9]])]
    assert [[k for k, _ in m.oir(fuerte * v)] for v in (.0005, .002, .004)] == [[], ["ladrido"], ["voces", "ladrido"]]
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
