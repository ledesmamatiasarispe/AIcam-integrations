"""Segunda opinión sobre las personas que marca el motor.

El detector sabe pocas cosas y a lo que no conoce le pone el nombre más parecido: un balde tirado puede salir como persona. Acá otro modelo (CLIP)
mira el recorte y elige entre las cosas comunes de una casa. Corre dentro del contenedor ronda y deja lo que piensa en opiniones.json: con eso
la ronda no sigue a lo que no es una persona y no se manda el aviso. Ante la duda, o si algo falla, sigue siendo una persona.
Lo que marcan las personas (aprender.py) corre la exigencia de los dos modelos, con tope. Uso: opinion.py probar | opinion.py medir (en el contenedor ronda)"""
import glob, hashlib, io, json, os, shutil, sys, time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import aprender, mirada

CARPETA, MOTOR = "/datos/clip", "http://motor:5000"
ARCHIVO = "/datos/ronda/opiniones.json"
ORIGEN = "https://huggingface.co/Xenova/clip-vit-base-patch16/resolve/342fdf2f67aded64d138ff074745fb4a5d2bba5f/"
ARCHIVOS = {  # nombre: (dónde está, huella)
    "vision.onnx": ("onnx/vision_model_quantized.onnx", "44eece4fe5fe4e0359a88268a327adf758633a1aade3917690b952bef1501f96"),
    "text.onnx": ("onnx/text_model_quantized.onnx", "9106b51e6c663a56b99182ec617c2b3d53577b037e7e24a7717eb78048a0c97a"),
    "tokenizer.json": ("tokenizer.json", "72ed5c96db5729294468543e4bc75fce14ca63f58e37300290189ba1c1e52b85"),
}
PERSONAS = ["a person", "the back of a person", "a man", "a child"]
COSAS = {"a bucket": "un balde", "a plant with leaves": "una planta", "a tree": "un árbol", "grass": "pasto", "a chair": "una silla", "a table": "una mesa",
         "a dog": "un perro", "a cat": "un gato", "a bird": "un pájaro", "a bicycle": "una bicicleta", "a car": "un auto", "a pipe": "un caño",
         "a wall": "una pared", "a roof": "un techo", "a lamp": "una lámpara", "a bag": "una bolsa", "clothes hanging on a line": "ropa colgada",
         "a broom": "una escoba", "a ball": "una pelota", "a toy": "un juguete", "a wheelbarrow": "una carretilla", "a hose": "una manguera",
         "a box": "una caja", "a window": "una ventana", "a door": "una puerta",
         "a coiled black cable": "un cable enrollado", "a garden hose on the floor": "una manguera", "a white drain pipe": "un caño",
         "a concrete floor": "el piso", "an empty patio": "un patio vacío", "a wooden beam": "una viga", "a plastic container on the grass": "un balde",
         "nothing, an empty place": "un lugar vacío", "a pipe on a ceiling": "un caño", "a cable on the floor": "un cable"}
# Medido el 2026-12-29 con 225 personas y las 27 falsas de una noche real. Una persona da normalmente .30 (casi todas entre .15 y .45) y la más difícil .075;
# oscurecidas, .10. Las falsas llegaron a .064. Con .15 ya se perderían 11 personas. Si se cambia COSAS hay que medir de nuevo.
LIMITE, LIMITE_NOCHE = .07, .075
# Un mismo caño visto de lejos engaña cada tanto. Lo que se parece a una falsa anterior de esa cámara tiene que convencer más. Medido el 2026-12-29: las
# falsas repetidas se parecen entre .897 y .946; de 80 personas pegadas delante del mismo caño, con .09 se pierden 2.
PARECIDA, SEGURA = .88, .09
# Lo que CLIP da por bueno lo mira también el modelo de la placa de video. Medido el 2026-12-29: de 69 personas (44 elegidas por difíciles) pierde 3, que son nucas
# pegadas a la cámara; las 4 falsas de esa mañana que CLIP había aceptado, una pila de cajones, dieron entre .28 y .39.
VISTA = .42
# Hasta dónde puede correr cada exigencia lo que marcaron personas: (piso, tope). Entre lo de siempre y el tope se descarta solo si dudan los dos modelos a la vez.
# Medido el 2026-12-29 con 252 personas: por debajo de .15 hay 21, y ninguna por debajo de SEGURA. Marcando todas las falsas de esa cámara y ningún acierto, 1 de las 252
# queda en manos de la placa; con tres personas mal marcadas como falsas, 2 en el peor caso. Los topes de la placa no se midieron: ver medir().
CLIP, PLACA = (.04, .15), (.30, .55)
# Quien decide es el modelo de la placa mirando la foto entera, no el recorte: así ve de qué es parte cada cosa. Medido el 2026-12-30 con detecciones reales: el caño, que en el
# recorte llegó a .82, en la foto entera no pasa de .17; 24 de 24 personas dan .88 o más, y una medio tapada por un vidrio, .38 (.80 en el recorte). Dos falsas de día llegan a .40 y .50.
# Entre los dos números decide lo demás.
# Lo chico no se descarta por esto (GRANDE: qué parte de la foto ocupa): alguien lejos se pierde al achicar la imagen.
NADIE, ALGUIEN, GRANDE = .2, .6, .04
FALSAS, CUANTAS = "/datos/ronda/falsas", 80  # recortes, por cámara y por lo que se creyó ver; cuántos se recuerdan
MARCADA = "Marcada a mano"  # así empieza la nota de lo que contestó una persona
opiniones, primera, listo = {}, {}, []  # listo: el modelo, cuando terminó de cargar


def es_persona(puntaje, gris):
    return puntaje >= (LIMITE_NOCHE if gris else LIMITE)


def exigencias(gris, va):
    """Lo que se le pide a cada modelo. va: cuánto lo corre lo aprendido, de -1 a 1 (ver aprender.comparar)."""
    mover = lambda base, piso, tope: base + ((tope - base) if va > 0 else (base - piso)) * va
    return mover(LIMITE_NOCHE if gris else LIMITE, *CLIP), mover(VISTA, *PLACA)


def en_la_foto(foto, caja, buscadas=("person",)):
    """Cuánto cree la placa que hay una persona, o lo que se busque, en ese lugar, mirando la foto entera. None si no se sabe: no contesta, o es algo chico y no lo vio."""
    if (r := mirada.mirar(foto)) is None:
        return None
    parte = lambda a, b: max(min(a[2], b[2]) - max(a[0], b[0]), 0) * max(min(a[3], b[3]) - max(a[1], b[1]), 0) / max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)
    cree = max((s for q, s, k in r if q in buscadas and max(parte(k, caja), parte(caja, k)) > .6), default=0)
    return cree if cree >= NADIE or (caja[2] - caja[0]) * (caja[3] - caja[1]) > GRANDE else None


def decidir(puntaje, gris, va, repetida, ve, escena=None):
    """Si es una persona. repetida: se parece a una falsa que anotó solo el sistema. ve: lo que dice la placa del recorte, y escena, de la foto entera; None si no se sabe."""
    if escena is not None:
        if escena >= ALGUIEN + .3 * max(va, 0):
            return True
        if escena < NADIE and va >= 0:
            return False
        if ve is not None and ve >= .75 and va <= 0:  # medio tapada
            return True
    clip, placa = exigencias(gris, va)
    if puntaje < clip and (va < 0 or not es_persona(puntaje, gris)):
        return False
    if repetida and not va:
        clip, placa = SEGURA, PLACA[1]
    if puntaje < clip:  # CLIP la daba por buena y lo aprendido no: decide la placa, y sin ella solo cae la muy dudosa
        return puntaje >= SEGURA if ve is None else ve >= placa
    return ve is None or ve >= min(VISTA, placa)


def recordar(camara, que, i, recorte):
    """Guarda el recorte de lo que el sistema descartó solo, para reconocerlo si se repite. Pesa poco (hasta SEGURA) y no se suma a lo que marcan las personas."""
    d = f"{FALSAS}/{camara}/{que}"
    os.makedirs(d, exist_ok=True)
    with open(f"{d}/{i}.jpg", "wb") as f:
        f.write(recorte)
    for n in sorted(os.listdir(d))[:-CUANTAS]:
        os.remove(f"{d}/{n}")


def olvidar(camara, que, i):
    try:
        os.remove(f"{FALSAS}/{camara}/{que}/{i}.jpg")
    except FileNotFoundError:
        pass


def repetida(numeros, camara, que, i, mirar, menos=0, sabidas={}):
    """Si se parece mucho a algo que el sistema ya descartó en esa cámara. menos: cuánto se parece a una que una persona dio por buena, que pesa más."""
    d = f"{FALSAS}/{camara}/{que}"
    for n in os.listdir(d) if os.path.isdir(d) else []:
        if n == i + ".jpg":
            continue
        ruta = f"{d}/{n}"
        if ruta not in sabidas:
            with open(ruta, "rb") as f:
                sabidas[ruta] = mirar(f.read())[3]
        if sum(a * b for a, b in zip(sabidas[ruta], numeros)) > max(PARECIDA, menos):
            return True
    return False


def vale(i, ahora):
    """Para la ronda: si ese objeto cuenta como persona. Mientras no haya opinión espera 4 segundos, y después le cree al motor."""
    if i in opiniones:
        return opiniones.get(i, {}).get("persona")
    return ahora - primera.setdefault(i, ahora) > 4


def avisar(e, guardadas, ahora):
    """Para los avisos: si esa detección merece uno. Sin opinión espera 15 segundos desde que apareció, y después avisa igual."""
    o = guardadas.get(e["id"])
    return bool(e.get("sub_label")) and not (o and o.get("mano")) or (o["persona"] if o else ahora - e["start_time"] > 15)


def bajar(carpeta=CARPETA, origen=ORIGEN, archivos=ARCHIVOS):
    os.makedirs(carpeta, exist_ok=True)
    for nombre, (donde, huella) in archivos.items():
        ruta = f"{carpeta}/{nombre}"
        if os.path.exists(ruta):
            continue
        with urlopen(origen + donde, timeout=60) as r:
            datos = r.read()
        if hashlib.sha256(datos).hexdigest() != huella:
            raise ValueError(f"{nombre} no es el archivo esperado")
        with open(ruta + ".tmp", "wb") as f:
            f.write(datos)
        os.replace(ruta + ".tmp", ruta)


def cargar():
    """Devuelve la función que mira un recorte: (puntaje de persona de 0 a 1, qué otra cosa parece, si está en blanco y negro, los números que lo describen)."""
    import numpy as np, onnxruntime as ort
    from PIL import Image
    from tokenizers import Tokenizer
    bajar()
    o = ort.SessionOptions()
    o.intra_op_num_threads = 2
    textos, palabras = ort.InferenceSession(CARPETA + "/text.onnx", o), Tokenizer.from_file(CARPETA + "/tokenizer.json")
    vision = ort.InferenceSession(CARPETA + "/vision.onnx", o)
    uno = lambda v: v / np.linalg.norm(v)

    def texto(t):
        i = np.array([palabras.encode(t).ids])
        datos = {"input_ids": i, "attention_mask": np.ones_like(i)}
        return uno(textos.run(["text_embeds"], {x.name: datos[x.name] for x in textos.get_inputs()})[0][0])

    clases = PERSONAS + list(COSAS)
    base = np.stack([uno(sum(texto(m % c) for m in ("a photo of %s", "a security camera photo of %s", "a blurry photo of %s"))) for c in clases])

    def mirar(datos):
        a = np.asarray(Image.open(io.BytesIO(datos)).convert("RGB").resize((224, 224), Image.BICUBIC), np.float32) / 255
        gris = float((a.max(2) - a.min(2)).mean()) < .04
        a = (a - (.48145466, .4578275, .40821073)) / (.26862954, .26130258, .27577711)
        v = uno(vision.run(["image_embeds"], {"pixel_values": a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0])
        s = np.exp(100 * base @ v)
        s, n = s / s.sum(), len(PERSONAS)
        return float(s[:n].sum()), list(COSAS.values())[int(s[n:].argmax())], gris, v.tolist()

    return mirar


def nombrar(img):
    """Nombre para un recorte que el detector llamó persona."""
    import cv2
    if not listo:
        return "persona"
    puntaje, parece, gris, _ = listo[0](cv2.imencode(".png", img)[1].tobytes())
    return "persona" if es_persona(puntaje, gris) else f"algo que parece {parece}"


def pedir(ruta, datos=None):
    with urlopen(Request(MOTOR + "/api" + ruta, datos and json.dumps(datos).encode(), {"Content-Type": "application/json"}), timeout=10) as r:
        return r.read()


def nota_de(que, vale_, va, puntaje, gris, otra, ve, parece, escena=None):
    """Por qué se decidió eso, para el Historial. Nombra lo aprendido solo si sin eso la decisión era otra."""
    if que != "person":
        return "" if vale_ else "Descartada por lo que enseñaste: se parece a falsas alarmas que marcaste en esta cámara."
    if escena is not None and vale_ == (escena >= ALGUIEN) and (vale_ or escena < NADIE):
        return "Una segunda mirada confirmó que parece una persona." if vale_ else "No parece una persona: la segunda mirada no vio a nadie en ese lugar."
    if vale_:
        return "Se tomó como persona por lo que enseñaste: se parece a otras de esta cámara que se habían descartado mal." if va < 0 and not decidir(puntaje, gris, 0, otra, ve) else "Una segunda mirada confirmó que parece una persona."
    if va > 0 and decidir(puntaje, gris, 0, otra, ve):
        return "Descartada por lo que enseñaste: se parece a falsas alarmas que marcaste en esta cámara, y los modelos dudaban."
    if otra and decidir(puntaje, gris, 0, False, ve):
        return "Igual a una falsa alarma anterior."
    return "No parece una persona." if ve is not None else f"No parece una persona. Lo más parecido: {parece}."


def repasar(mirar, vistos, guardar, actividad):
    """Mira las personas que hay ahora y las recién terminadas. actividad: lo que el motor ve en cada cámara, que incluye dudas sin registrar. vistos: huella del último recorte de cada una, para no repetir."""
    ahora = time.time()
    lista = json.loads(pedir("/events?limit=50&in_progress=1")) + json.loads(
        pedir(f"/events?limit=50&after={ahora - 120}"))
    cambio = False
    aprender.pendientes(mirar)
    marcadas = {m["id"]: m["es"] for m in aprender.hacer("SELECT id, es FROM marcas")}
    ensenado = {(m["camara"], m[k]) for m in aprender.hacer("SELECT DISTINCT camara, que, es FROM marcas WHERE v IS NOT NULL") for k in ("que", "es")}
    dudas = [{"id": o["id"], "camera": c, "label": "person"} for c, objetos in list(actividad.items()) for o in objetos if o["label"] == "person"]
    for i, e in {e["id"]: e for e in dudas + lista}.items():
        antes, camara, que = opiniones.get(i, {}), e["camera"], e["label"]
        if i in marcadas:  # lo que dijo una persona no se vuelve a discutir
            es = marcadas[i] == ("person" if e.get("era") == "person" else que)
            if (antes.get("mano"), antes.get("persona")) != (True, es):
                opiniones[i], cambio = {"persona": es, "hora": ahora, "mano": True}, True
            continue
        if antes.get("mano"):  # borraron lo marcado: vuelve a opinar el sistema
            opiniones.pop(i), vistos.pop(i, None)
            antes = {}
        if que != "person" and (camara, que) not in ensenado:  # de lo demás solo se sabe lo que marcó una persona
            continue
        if not antes.get("persona") or que != "person" and not e.get("sub_label"):  # basta con que una vez haya parecido una persona
            try:
                recorte = pedir(f"/events/{i}/thumbnail.jpg")
            except HTTPError:  # todavía no tiene recorte, o el motor ya la descartó
                continue
            if vistos.get(i) != hash(recorte):
                vistos[i] = hash(recorte)
                puntaje, parece, gris, numeros = mirar(recorte)
                va, menos = aprender.comparar(numeros, camara, que, i)
                escena = en_la_foto(pedir(f"/events/{i}/snapshot.jpg"), e["caja"]) if que == "person" and e.get("caja") else None
                medio = escena is not None and NADIE <= escena < ALGUIEN + .3
                ve, otra = None, que == "person" and repetida(numeros, camara, que, i, mirar, menos)
                if (medio or puntaje >= min(exigencias(gris, va)[0], exigencias(gris, 0)[0]) if que == "person" else va > 0 and que in mirada.QUE.values()) and (r := mirada.mirar(recorte)) is not None:
                    ve = max((v[1] for v in r if v[0] == que), default=0)
                vale_ = decidir(puntaje, gris, va, otra, ve, escena) if que == "person" else va <= 0 or ve is not None and ve >= VISTA
                opiniones[i] = {"persona": vale_, "parece": parece, "puntaje": round(puntaje, 3), "hora": ahora, "repetida": otra, "placa": ve, "escena": escena, "nota": nota_de(que, vale_, va, puntaje, gris, otra, ve, parece, escena)}
                if que == "person":
                    aprender.intentar("INSERT OR REPLACE INTO miradas(id, hora, clip, placa) VALUES(?,?,?,?)", i, ahora, puntaje, ve)
                    if vale_:
                        olvidar(camara, que, i)  # con un recorte mejor resultó que sí era
                    elif not es_persona(puntaje, gris) and not (escena or 0) >= NADIE:
                        recordar(camara, que, i, recorte)
                elif vale_ and (nombre := aprender.nombre_de(numeros, camara, que, i)):
                    pedir(f"/events/{i}/nombre", {"nombre": nombre, "solo": True})
                cambio = True
                print(time.strftime("%H:%M:%S"), camara, que if vale_ else f"no es {que}, parece {parece}", round(puntaje, 3), "repetida" if otra else "", f"enseñado {va:+.2f}" if va else "", "" if ve is None else f"placa {ve}", "" if escena is None else f"escena {escena}", flush=True)
        o = opiniones[i]
        if "start_time" not in e:  # todavía es una duda: no está en el Historial
            continue
        if not o["persona"] and not e.get("descartada"):  # apenas se sabe: un caño quieto puede seguir ahí por horas
            pedir(f"/events/{i}/description", {"description": o["nota"], "descartada": True, "solo": True})
        elif o["persona"] and (e.get("descartada") or que == "person" and e.get("data", {}).get("description", "") is None):  # con un recorte mejor resultó que sí era, o no tenía nota
            pedir(f"/events/{i}/description", {"description": o["nota"], "solo": True})
    if cambio:
        for i in [i for i, o in opiniones.items() if ahora - o["hora"] > 86400]:
            opiniones.pop(i)
            vistos.pop(i, None)
        guardar(ARCHIVO, opiniones)
    for i in [i for i, h in primera.items() if ahora - h > 86400]:
        primera.pop(i)


def vigilar(guardar, actividad):
    vistos, limpio = {}, 0
    traer = lambda camara: pedir(f"/{camara}/latest.jpg")
    while True:
        try:
            if not listo:
                listo.append(cargar())
            repasar(listo[0], vistos, guardar, actividad)
        except Exception as x:  # sin segunda opinión todo sigue como antes: vale lo que diga el motor
            print("segunda opinión:", x, flush=True)
            time.sleep(5)  # menos que lo que esperan los avisos: si no, al reiniciar el motor avisa sin preguntar
        try:
            if listo:
                aprender.repasar(listo[0], traer)
            if time.time() - limpio > 3600:
                limpio = time.time()
                aprender.limpiar()
        except Exception as x:
            print("lugares:", type(x).__name__, x, flush=True)
        time.sleep(1)


def medir():
    """Con las fotos guardadas en esta PC, cuánto se perdería o se ganaría con lo aprendido. No cambia nada."""
    mirar, todas, antes = cargar(), [], None
    while tanda := json.loads(pedir("/events?labels=person&limit=500" + (f"&before={antes}" if antes else ""))):
        todas, antes = todas + tanda, tanda[-1]["start_time"]
    marcas, filas = {m["id"]: m["es"] for m in aprender.hacer("SELECT id, es FROM marcas")}, []
    for e in todas:
        try:
            foto = pedir(f"/events/{e['id']}/thumbnail.jpg")
        except HTTPError:
            continue
        puntaje, _, gris, v = mirar(foto)
        ve = mirada.mirar(foto)
        filas.append((e, marcas.get(e["id"]), puntaje, gris, None if ve is None else max((x[1] for x in ve if x[0] == "person"), default=0), aprender.comparar(v, e["camera"], "person", e["id"])[0]))
    for titulo, van in (("Personas marcadas a mano", lambda e, es: es == "person"), ("Falsas marcadas a mano", lambda e, es: es not in (None, "person")), ("Sin marcar, que el sistema dio por buenas (no es seguro que lo sean)", lambda e, es: es is None and not e["descartada"])):
        suyas = [f for f in filas if van(*f[:2])]
        pasan = lambda va, **k: sum(decidir(p, g, a if va is None else va, False, k.get("ve", ve)) for _, _, p, g, ve, a in suyas)
        print(f"{titulo}: {len(suyas)}. Quedan como persona: {pasan(0)} sin aprender, {pasan(None)} con lo aprendido, {pasan(1 / 3)}, {pasan(2 / 3)} y {pasan(1)} si todas se parecieran a 1, 2, o 3 falsas marcadas. Con el tope y la placa apagada: {pasan(1, ve=None)}.")
        print("  puntajes de la placa, de menor a mayor:", " ".join(f"{x:.2f}" for x in sorted(f[4] for f in suyas if f[4] is not None)[:40]))
    for l in aprender.como_dict("SELECT * FROM lugares"):
        print(f"Lugar {l['nombre']}: probando cada ejemplo contra los demás, {'{} aciertos, {} dudas y {} errores'.format(*aprender.examen(aprender.ejemplos_de(l['id']), l['estados']))}.")


def probar():
    assert es_persona(.07, False) and not es_persona(.064, False) and es_persona(.075, True) and not es_persona(.07, True)
    e = {"id": "a", "start_time": 100}
    assert not avisar(e, {}, 110) and avisar(e, {}, 116) and avisar(e, {"a": {"persona": True}}, 101)
    assert not avisar(e, {"a": {"persona": False}}, 200) and avisar({**e, "sub_label": "Ana"}, {"a": {"persona": False}}, 200)
    assert not decidir(.08, True, 0, True, None) and decidir(.09, True, 0, True, None) and decidir(.08, True, 0, True, .6) and not decidir(.08, True, 0, True, .5)  # repetida, anotada por el sistema
    # con todo lo aprendido en contra: solo cae si dudan los dos modelos, y sin la placa solo la muy dudosa
    assert not decidir(.14, False, 1, False, .5) and decidir(.14, False, 1, False, .55) and decidir(.15, False, 1, False, .42) and decidir(.09, False, 1, False, None) and not decidir(.08, False, 1, False, None)
    assert not decidir(.05, False, 0, False, .9) and decidir(.05, False, -1, False, .3) and not decidir(.03, False, -1, False, .9) and not decidir(.05, False, -1, False, .2)  # aflojar también tiene piso
    assert decidir(.12, False, 1 / 3, False, .1) is False and decidir(.12, False, 1 / 3, False, .42) and exigencias(False, 0) == (LIMITE, VISTA)
    # la foto entera manda: ni CLIP ni el parecido con una falsa la discuten, salvo que una persona haya enseñado lo contrario
    assert decidir(.01, False, 0, True, None, .6) and not decidir(.9, False, 0, False, .9, .19) and not decidir(.05, False, 1, False, .7, .8) and decidir(.05, False, 1, False, None, .9)
    assert decidir(.05, False, 0, False, .8, .38) and not decidir(.05, False, 0, False, .68, .4) and decidir(.08, False, 0, False, .5, .3)
    placa, caja = mirada.mirar, [.8, 0, 1, 1]
    for r, k, da in ((None, caja, None), ([], caja, 0), ([], [.5, .5, .6, .6], None), ([("person", .9, [.79, 0, 1, .9])], caja, .9), ([("person", .9, [0, 0, .3, .9]), ("dog", .9, caja)], caja, 0), ([("person", .1, [.5, .5, .6, .6])], [.5, .5, .6, .6], None)):
        mirada.mirar = lambda _: r
        assert en_la_foto(b"", k) == da, (r, k)
    mirada.mirar = placa
    assert avisar({**e, "sub_label": "Ana"}, {"a": {"persona": True, "mano": True}}, 101) and not avisar({**e, "sub_label": "Ana"}, {"a": {"persona": False, "mano": True}}, 101)
    assert not vale("x", 10) and vale("x", 15)
    import tempfile
    global pedir, FALSAS
    fijas, FALSAS = FALSAS, tempfile.mkdtemp()
    base, aprender.ARCHIVO = aprender.ARCHIVO, FALSAS + ".db"
    real, evento, notas = pedir, {"id": "b", "camera": "c", "label": "person", "start_time": 1, "end_time": None}, []
    recorte, mirado = [b"1"], []

    def pedir(ruta, datos=None):
        if datos:
            assert datos["solo"]
            notas.append(datos.get("description") or datos["nombre"])
            if "description" in datos:
                evento["descartada"] = datos.get("descartada", False)
        return recorte[0] if ruta.endswith("thumbnail.jpg") else json.dumps([evento]).encode()

    placa, mirada.mirar = mirada.mirar, lambda _: None
    mirar = lambda d: mirado.append(d) or {b"1": (.01, "un balde", False, [1, 0]), b"2": (.5, "un balde", False, [0, 1]), b"3": (.08, "un balde", False, [.9, .1]), b"4": (.09, "un balde", False, [.9, .1])}[d]
    v, g = {}, lambda *_: None
    repasar(mirar, v, g, {})
    repasar(mirar, v, g, {})
    assert len(mirado) == 1 and not vale("b", 0) and len(notas) == 1 and evento["descartada"]  # se descarta sin esperar a que se vaya; el mismo recorte no se mira dos veces
    evento["end_time"] = 5
    repasar(mirar, v, g, {})
    repasar(mirar, v, g, {})
    assert notas == ["No parece una persona. Lo más parecido: un balde."]
    recorte[0] = b"2"  # mejor recorte: era una persona
    repasar(mirar, v, g, {})
    assert not evento["descartada"] and notas[-1].startswith("Una segunda mirada")
    recorte[0] = b"1"
    repasar(mirar, v, g, {})
    assert vale("b", 0) and len(mirado) == 2
    repasar(mirar, v, g, {"c": [{"id": "d", "label": "person"}, {"id": "f", "label": "car"}]})
    assert not vale("d", 0) and "f" not in opiniones  # el motor la sigue pero todavía no la registró
    assert os.listdir(FALSAS + "/c/person") == ["d.jpg"], "la que resultó ser persona no queda como falsa"
    for i, r, es in (("g", b"3", False), ("h", b"4", True)):  # se parece a una falsa: tiene que convencer más
        recorte[0] = r
        evento.update(id=i, descartada=False)
        repasar(mirar, v, g, {})
        assert opiniones[i]["persona"] == es and opiniones[i]["repetida"]
    assert notas[-1] == "Igual a una falsa alarma anterior."
    for i, r, es in (("m", [("person", .3, []), ("cat", .9, [])], False), ("n", [("person", .5, [])], True), ("o", [], False), ("p", None, True)):  # lo que dice la placa de video
        mirada.mirar, recorte[0] = lambda _: r, b"2"
        evento.update(id=i, descartada=False)
        repasar(mirar, v, g, {})
        assert opiniones[i]["persona"] == es, i
    assert notas[-1] == "No parece una persona."
    mirada.mirar, recorte[0] = placa, b"4"
    for nota, van in ((None, 1), ("Marcada a mano como falsa alarma.", 0)):  # lo que marcó una persona no se pisa
        evento.update(id="n", descartada=False, data={"description": nota}), notas.clear()
        repasar(mirar, v, g, {})
        assert notas == ["Una segunda mirada confirmó que parece una persona."] * van
    del evento["data"]
    def marca(i, es, foto, que="person", descartada=False, nombre=""):
        aprender.marcar({"id": i, "camera": "c", "label": que, "descartada": descartada, "data": {"top_score": .8, "description": None}}, es, nombre, foto)

    def mira(i, r, ve=None, **mas):
        recorte[0], mirada.mirar = r, lambda _: None if ve is None else [("person", ve, []), ("motorcycle", ve, [])]
        evento.update({"id": i, "label": "person", "end_time": 9, "descartada": False, "data": {"description": None}, **mas}), notas.clear()
        repasar(mirar, v, g, {})
        return opiniones.get(i, {}).get("persona")

    olvidar("c", "person", "d"), olvidar("c", "person", "g"), olvidar("c", "person", "nada")
    fotos = {b"1": (.01, [1, 0]), b"2": (.5, [0, 1]), b"3": (.12, [1, 0]), b"4": (.3, [1, 0]), b"5": (.05, [0, 1])}
    mirar = lambda d: (fotos[d][0], "un balde", False, fotos[d][1])
    assert mira("q0", b"3", .5)
    [marca(f"f{k}", "", b"3") for k in range(3)]
    assert not mira("q1", b"3", .5) and notas[0].startswith("Descartada por lo que enseñaste")
    assert mira("q2", b"3", .6) and mira("q3", b"4", .43) and mira("q4", b"3") and "enseñaste" not in notas[0], "una persona delante del mismo fondo sigue siendo persona si un modelo está seguro"
    assert not mira("q5", b"1", .9) and notas == ["No parece una persona. Lo más parecido: un balde."]  # esto ya era así: no se le echa la culpa a lo aprendido
    marca("r1", "person", b"3")
    assert mira("q6", b"3", .5), "contradictorio: vale la exigencia de siempre"
    assert not mira("q7", b"5", .9)
    [marca(f"p{k}", "person", b"5", descartada=True) for k in range(3)]
    assert mira("q8", b"5", .9) and "que se habían descartado mal" in notas[0]
    marca("q8", "", b"5")
    assert not mira("q8", b"5", .9) and opiniones["q8"]["mano"] and not notas and not avisar(evento, opiniones, 999)
    evento.update(label="dog", era="person"), marca("q8", "dog", b"5")
    repasar(mirar, v, g, {})
    assert not opiniones["q8"]["persona"]  # corregida a perro: no es una persona para la ronda
    evento.pop("era"), aprender.hacer("DELETE FROM marcas WHERE id = 'q8'")
    assert mira("q8", b"5", .9) and not opiniones["q8"].get("mano")  # borrada la marca, opina de nuevo el sistema
    aprender.hacer("DELETE FROM marcas")
    assert mira("q9", b"3", .5) and not mira("q10", b"5", .9) and not notas[0].startswith("Desc")  # borrado lo enseñado, todo como antes
    marca("j", "", b"1", "motorcycle")
    assert not mira("k", b"1", .1, label="motorcycle") and mira("k2", b"1", .9, label="motorcycle") and mira("k3", b"2", label="motorcycle") and mira("k4", b"1", label="car") is None
    [marca(f"n{k}", "car", b"2", "car", nombre="Mi auto") for k in range(3)]
    assert mira("k5", b"2", label="car") and notas == ["Mi auto"]
    mirada.mirar = placa
    shutil.rmtree(FALSAS)
    [os.remove(x) for x in glob.glob(aprender.ARCHIVO + "*")]
    aprender.ARCHIVO = base
    FALSAS, pedir = fijas, real
    opiniones.clear(), primera.clear()
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
elif __name__ == "__main__" and sys.argv[1:] == ["medir"]:
    medir()
