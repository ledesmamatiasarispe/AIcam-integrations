"""Lo que enseñan las personas: si una detección estuvo bien, cómo se llama una cosa y cómo está un lugar (portón abierto o cerrado).
Uso: aprender.py probar
No se reentrena ningún modelo: se guardan ejemplos marcados por personas, con los 512 números que CLIP ya calcula, y lo nuevo se compara con ellos.
La web anota los ejemplos y el contenedor ronda, que tiene CLIP cargado, saca los números. Lo que el sistema supone solo no entra acá: así no se refuerza a sí mismo."""
import array, contextlib, json, math, os, re, sqlite3, sys, time
import camaras

ARCHIVO, DATOS = "/datos/aprendido.db", "/datos"
# Medido el 2026-12-29 con 252 personas y 38 falsas reales. Las falsas repetidas de un mismo lugar se parecen .90 o más; pero dos personas cualquiera delante de la
# misma cámara llegan a .92, y una persona y una falsa a .94: por eso cuenta de qué lado hay más ejemplos y cuál se parece más, y no alcanza con parecerse a uno.
PARECIDA, VENTAJA, LLENO = .88, .02, 3  # desde cuánto se parecen; cuánto más que al otro lado; y cuántos ejemplos de diferencia para llegar al tope
# Con hasta 10 ejemplos seguidos y .94, otra persona de la misma cámara coincide 3 de cada 1000 veces; con .92, 25. Con animales y autos no se pudo medir: hay muy pocos.
NOMBRE, NOMBRE_OTRA = .94, .01
TOPE = 300  # ejemplos por cámara y por tipo; se van los más viejos
SONIDOS, TOPE_SONIDO = ("ladrido", "alarma"), .7  # los que cansan de tan repetidos. Con un grito, un vidrio o un disparo es preferible que sobre un aviso
MINIMO, CERCA, SEGURO, CADA, SOSTIENE, LUGARES = 3, .85, .8, 15, 3, 10  # de los lugares: ejemplos de cada estado, parecido, seguridad, segundos entre miradas, miradas seguidas iguales para creerlo, y cuántos lugares como mucho
LUZ = ("de día", "de noche, en blanco y negro")
cuenta, ubicada, referencias = {}, {}, {}  # del programa ronda: miradas seguidas iguales de cada lugar; dónde quedó cada cámara que gira; y los puntos de cada imagen de referencia


confirmados = []  # las detecciones que alguien confirmó recién: a su lugar se le termina la pausa entre avisos


def hacer(orden, *datos):
    """Una consulta falla en silencio y devuelve nada: que esto ande mal no puede frenar los avisos ni el historial."""
    lee = orden.startswith("SELECT")
    if lee and not os.path.exists(ARCHIVO):
        return []
    try:
        with contextlib.closing(sqlite3.connect(ARCHIVO, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if not lee:
                db.executescript("""PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS marcas(id TEXT PRIMARY KEY, camara TEXT, que TEXT, es TEXT, nombre TEXT, hora REAL, foto BLOB, v BLOB, seguridad REAL, nota TEXT, descartada INTEGER);
                    CREATE TABLE IF NOT EXISTS miradas(id TEXT PRIMARY KEY, hora REAL, clip REAL, placa REAL);
                    CREATE TABLE IF NOT EXISTS avisados(id TEXT PRIMARY KEY, hora REAL);
                    CREATE TABLE IF NOT EXISTS sin_confirmar(id TEXT PRIMARY KEY, titulo TEXT, texto TEXT, desde REAL, ultimo REAL, veces INTEGER);
                    CREATE TABLE IF NOT EXISTS mandados(n INTEGER PRIMARY KEY AUTOINCREMENT, hora REAL, titulo TEXT, texto TEXT, ir TEXT, nivel TEXT);
                    CREATE TABLE IF NOT EXISTS lugares(id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT, camara TEXT, area TEXT, estados TEXT, avisa TEXT DEFAULT '', donde TEXT, estado TEXT DEFAULT '', desde REAL, ahora TEXT DEFAULT '', seguro REAL, mirado REAL, porque TEXT DEFAULT '');
                    CREATE TABLE IF NOT EXISTS vistas(id INTEGER PRIMARY KEY AUTOINCREMENT, lugar INTEGER, noche INTEGER, x REAL DEFAULT 0, y REAL DEFAULT 0, foto BLOB);
                    CREATE TABLE IF NOT EXISTS muestras(id INTEGER PRIMARY KEY AUTOINCREMENT, lugar INTEGER, estado TEXT, hora REAL, foto BLOB, v BLOB, noche INTEGER, mal TEXT);
                    CREATE TABLE IF NOT EXISTS cambios(id INTEGER PRIMARY KEY AUTOINCREMENT, lugar INTEGER, estado TEXT, hora REAL, seguro REAL, avisado INTEGER DEFAULT 0);""")
            return db.execute(orden, datos).fetchall()
    except sqlite3.Error as x:
        print("aprendido:", type(x).__name__, x, file=sys.stderr, flush=True)
        if lee:
            return []
        raise OSError("no se pudo anotar lo aprendido") from x


def intentar(orden, *datos):
    """Anota si puede. Para lo que no tiene que frenar a quien vigila."""
    with contextlib.suppress(OSError):
        hacer(orden, *datos)


guardado = lambda v: array.array("f", v).tobytes()
leido = lambda b: array.array("f", b)
parecido = math.sumprod


# ---- detecciones

def marcar(e, es, nombre, foto):
    """Lo que dijo una persona de una detección. es: qué era de verdad, o vacío si no era nada. Guarda cómo estaba, para poder deshacerlo."""
    que = e.get("era") or e["label"]
    hacer("""INSERT INTO marcas(id, camara, que, es, nombre, hora, foto, seguridad, nota, descartada) VALUES(?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(id) DO UPDATE SET es = excluded.es, nombre = excluded.nombre, hora = excluded.hora""",
          e["id"], e["camera"], que, es, nombre, time.time(), foto, e["data"]["top_score"], e["data"]["description"], int(e["descartada"]))
    hacer("DELETE FROM marcas WHERE id IN (SELECT id FROM marcas WHERE camara = ? AND que = ? ORDER BY hora DESC LIMIT -1 OFFSET ?)", e["camera"], que, TOPE)


def marca(i):
    return next(iter(hacer("SELECT id, camara, que, es, nombre, hora, nota, descartada FROM marcas WHERE id = ?", i)), None)


def comparar(v, camara, que, i):
    """Cuánto corre la exigencia lo que marcaron personas en esa cámara: de -1 (más fácil) a 1 (más difícil); 0 si no hay parecidas o se contradicen.
    También, cuánto se parece a la más parecida de las que eran de verdad. Todas las verdaderas frenan a las falsas, pero solo las que el sistema había descartado
    mal aflojan la exigencia: si la aflojaran los aciertos, cada «Estuvo bien» traería falsas alarmas."""
    falsas, reales, perdidas = [], [], []
    for m in hacer("SELECT es, descartada, v FROM marcas WHERE camara = ? AND ? IN (que, es) AND id != ? AND v IS NOT NULL", camara, que, i):
        if (p := parecido(leido(m["v"]), v)) > PARECIDA:
            (reales if m["es"] == que else falsas).append(p)
            if m["es"] == que and m["descartada"]:
                perdidas.append(p)
    va = lambda a, b: min(len(a) - len(b), LLENO) / LLENO if len(a) > len(b) and max(a) > max(b, default=0) + VENTAJA else 0
    return va(falsas, reales) or -va(perdidas, falsas), max(reales, default=0)


def nombre_de(v, camara, que, i):
    """El nombre propio de esa cosa, si se parece mucho a varias con ese nombre y a ninguna otra del mismo tipo. Personas nunca: para eso están las caras."""
    if que == "person":
        return None
    grupos = {}
    for m in hacer("SELECT es, nombre, v FROM marcas WHERE camara = ? AND ? IN (que, es) AND id != ? AND v IS NOT NULL", camara, que, i):
        grupos.setdefault(m["nombre"] if m["es"] == que else "", []).append(parecido(leido(m["v"]), v))
    mejor = max((n for n in grupos if n), key=lambda n: max(grupos[n]), default=None)
    if not mejor or len(grupos[mejor]) < MINIMO:
        return None
    uno, dos = sorted(grupos.pop(mejor))[:-3:-1]
    return mejor if uno >= NOMBRE and dos >= NOMBRE - .02 and max((max(g) for g in grupos.values()), default=0) < uno - NOMBRE_OTRA else None


def pendientes(mirar):
    """Saca los números de lo que la web marcó recién."""
    for m in hacer("SELECT id, foto FROM marcas WHERE v IS NULL AND foto IS NOT NULL LIMIT 10"):
        try:
            v = guardado(mirar(m["foto"])[3])
        except OSError as x:  # una foto rota: no enseña, pero la marca queda
            print("ejemplo:", m["id"], x, flush=True)
            intentar("UPDATE marcas SET foto = NULL WHERE id = ?", m["id"])
        else:
            intentar("UPDATE marcas SET v = ? WHERE id = ?", v, m["id"])


def minimo_sonido(camara, que):
    """Cuánta seguridad se le pide a un sonido para avisar. Sube solo con tres falsas más que verdaderas en esa cámara, con tope, y nunca por encima de una verdadera."""
    falsas, reales = ([m["seguridad"] or 0 for m in hacer(f"SELECT seguridad FROM marcas WHERE camara = ? AND que = ? AND es {'=' if si else '!='} que", camara, que)] for si in (0, 1))
    return min(max(falsas) + .01, TOPE_SONIDO, *reales) if que in SONIDOS and len(falsas) - len(reales) >= 3 else 0


def anotar_aviso(i):
    intentar("INSERT OR REPLACE INTO avisados VALUES(?,?)", i, time.time())


# ---- lugares

def segura(p):
    return f"{min(round(p * 100), 99)} %"


def estado_de(v, noche, ejemplos, estados, minimo=MINIMO):
    """(estado o vacío si no sabe, seguridad, por qué no sabe). ejemplos: [(estado, números, si es de noche)]. De noche solo cuentan los de noche: si no, la falta de color pesaría más que el estado."""
    partes = {x: sorted((parecido(w, v) for e, w, n in ejemplos if e == x and bool(n) == bool(noche)), reverse=True)[:2] for x in estados}
    hay = {x: sum(e == x and bool(n) == bool(noche) for e, _, n in ejemplos) for x in estados}
    if faltan := [f"{x}, {minimo - n}" for x, n in hay.items() if n < minimo]:
        return "", 0, f"Faltan ejemplos {LUZ[bool(noche)]}: {'; '.join(faltan)}."
    puntos = {x: sum(p) / len(p) for x, p in partes.items()}  # con los dos más parecidos, uno solo mal marcado no decide
    mejor = max(puntos, key=puntos.get)
    p = 1 / sum(math.exp(100 * (q - puntos[mejor])) for q in puntos.values())  # 100: la escala propia de CLIP
    if puntos[mejor] < CERCA:
        return "", p, "No se parece a ninguno de los ejemplos: puede haber algo tapando, otra luz, o haberse movido la cámara."
    return (mejor, p, "") if p >= SEGURO else ("", p, f"Duda: lo más parecido es {mejor}, pero no está seguro.")


def ejemplos_de(lugar):
    return [(m["estado"], leido(m["v"]), m["noche"]) for m in hacer("SELECT estado, v, noche FROM muestras WHERE lugar = ? AND v IS NOT NULL", lugar)]


def examen(ejemplos, estados):
    """Prueba cada ejemplo contra los demás: (aciertos, dudas, errores)."""
    r = [0, 0, 0]
    for k, (e, v, n) in enumerate(ejemplos):
        dice = estado_de(v, n, ejemplos[:k] + ejemplos[k + 1:], estados, 2)[0]
        r[0 if dice == e else 2 if dice else 1] += 1
    return r


def un_lugar(i):
    return next(iter(como_dict("SELECT * FROM lugares WHERE id = ?", i)), None)


def como_dict(orden, *datos):
    return [{**dict(f), **{k: json.loads(f[k] or "null") for k in ("area", "estados", "donde")}} for f in hacer(orden, *datos)]


def hacia(camara):
    """Qué ve ahora una cámara que gira, o None si se está moviendo o no se sabe."""
    return camaras.leer(f"{DATOS}/ronda/{camara}/mirando.json") or None


def misma_vista(a, b):
    return bool(a and b) and all(abs(x - y) < .1 * lado for x, y, lado in zip(a, b, (a[1], a[1], a[3], a[3])))


def como_esta(l, ahora):
    """En palabras, cómo está ese lugar."""
    if not l["mirado"] or ahora - l["mirado"] > 180:
        return "no sé: todavía no lo miré." if not l["mirado"] else "no sé: hace rato que no lo puedo mirar."
    ultimo = f" Lo último seguro fue {l['estado']}, desde {cuando(l['desde'], ahora)}." if l["estado"] else ""
    if l["ahora"] and l["ahora"] == l["estado"]:
        return f"{l['estado']}, con {segura(l['seguro'])} de seguridad, desde {cuando(l['desde'], ahora)}."
    return (f"parece {l['ahora']}, falta confirmarlo." if l["ahora"] else f"no sé. {l['porque']}") + ultimo


def cuando(t, ahora):
    return time.strftime("las %H:%M" if time.localtime(t)[:3] == time.localtime(ahora)[:3] else "el %d/%m a las %H:%M", time.localtime(t))


def recortar(foto, area, corrido=(0, 0)):
    """La parte elegida, en jpg, y si la imagen entera está en blanco y negro. Nada si quedó afuera."""
    import cv2
    alto, ancho = foto.shape[:2]
    x0, x1, y0, y1 = (round(v * t - c) for v, t, c in zip(area, (ancho, ancho, alto, alto), (corrido[0], corrido[0], corrido[1], corrido[1])))
    a, b, c, d = max(x0, 0), min(x1, ancho), max(y0, 0), min(y1, alto)
    if b - a < 8 or d - c < 8 or (b - a) * (d - c) < .8 * (x1 - x0) * (y1 - y0):
        return None, False
    chica = cv2.resize(foto, (160, 90), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", cv2.resize(foto[c:d, a:b], (224, 224), interpolation=cv2.INTER_AREA))[1].tobytes(), bool((chica.max(2) - chica.min(2).astype("float32")).mean() < 5)


def abrir(jpg):
    import cv2, numpy as np
    return cv2.imdecode(np.frombuffer(jpg, np.uint8), 1)


def ubicar(l, foto):
    """Cuántos puntos se corrió la vista de una cámara que gira respecto de la del día en que se armó el lugar: al volver nunca queda igual. None si no la reconoce."""
    import cv2, entorno
    puntos = lambda f: entorno.rasgos_finos(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
    refs = []
    for r in hacer("SELECT id, x, y, foto FROM vistas WHERE lugar = ?", l["id"]):
        if r["id"] not in referencias:
            referencias[r["id"]] = puntos(abrir(r["foto"]))
        refs.append(((r["x"], r["y"], 1), referencias[r["id"]]))
    return entorno.situar(puntos(foto), refs, foto.shape[1], foto.shape[0])


def aprender_muestra(m, mirar, ubicar=ubicar):
    """Un ejemplo recién anotado, que llega con la imagen entera: la recorta y saca los números."""
    l = un_lugar(m["lugar"])
    foto, corrido, mal = abrir(m["foto"]), (0, 0), ""
    if not l or foto is None:
        return hacer("DELETE FROM muestras WHERE id = ?", m["id"])
    if l["donde"]:
        for r in hacer("SELECT id, foto FROM vistas WHERE lugar = ? AND noche IS NULL", l["id"]):  # la que sacó la web al armar el lugar
            hacer("UPDATE vistas SET noche = ? WHERE id = ?", recortar(abrir(r["foto"]), [0, 1, 0, 1])[1], r["id"])
        donde = ubicar(l, foto)
        _, noche = recortar(foto, [0, 1, 0, 1])
        if not donde and not hacer("SELECT 1 FROM vistas WHERE lugar = ? AND noche = ?", l["id"], noche):  # la primera con esta luz: pasa a ser la referencia
            hacer("INSERT INTO vistas(lugar, noche, foto) VALUES(?,?,?)", l["id"], noche, m["foto"])
            donde = 0, 0
        corrido, mal = donde or (0, 0), "" if donde else "No reconocí hacia dónde miraba la cámara."
    recorte, noche = (None, False) if mal else recortar(foto, l["area"], corrido)
    if not recorte:
        return hacer("UPDATE muestras SET foto = NULL, mal = ? WHERE id = ?", mal or "Esa parte quedaba fuera de la imagen.", m["id"])
    hacer("UPDATE muestras SET foto = ?, v = ?, noche = ? WHERE id = ?", recorte, guardado(mirar(recorte)[3]), noche, m["id"])


def ver_lugar(l, mirar, traer, ubicar=ubicar):
    """(estado o vacío, seguridad, por qué no sabe) de ahora mismo. traer: devuelve la imagen de una cámara."""
    if l["donde"]:
        ruta, mira = f"{DATOS}/ronda/{l['camara']}/mirando.json", hacia(l["camara"])
        if not mira:
            return "", 0, "La cámara se está moviendo, o no sé hacia dónde mira."
        if not misma_vista(l["donde"], mira):
            return "", 0, "La cámara apunta a otro lado. Mientras siga así, los ejemplos de este lugar no sirven."
        giro = os.stat(ruta).st_mtime_ns
    foto = abrir(traer(l["camara"]))
    corrido = 0, 0
    if l["donde"]:
        if ubicada.get(l["id"], (0,))[0] != giro:  # mientras no gire, queda donde estaba
            if not (donde := ubicar(l, foto)):
                return "", 0, "No reconozco bien hacia dónde mira la cámara."
            ubicada[l["id"]] = giro, donde
        corrido = ubicada[l["id"]][1]
        if hacia(l["camara"]) != mira or os.stat(ruta).st_mtime_ns != giro:
            return "", 0, "La cámara se está moviendo, o no sé hacia dónde mira."
    recorte, noche = recortar(foto, l["area"], corrido)
    if not recorte:
        return "", 0, "Esa parte quedó fuera de la imagen."
    return estado_de(mirar(recorte)[3], noche, ejemplos_de(l["id"]), l["estados"])


def seguir(l, dice, p, porque, ahora):
    """Anota lo que se vio. El estado cambia solo si se repite en varias miradas seguidas; si duda, queda el último seguro."""
    antes, veces, hora = cuenta.get(l["id"], ("", 0, 0))
    veces = veces + 1 if dice and dice == antes and ahora - hora < 4 * CADA else 1
    cuenta[l["id"]] = dice, veces, ahora
    hacer("UPDATE lugares SET ahora = ?, seguro = ?, porque = ?, mirado = ? WHERE id = ?", dice, p, porque, ahora, l["id"])
    if dice and dice != l["estado"] and veces >= SOSTIENE:
        hacer("UPDATE lugares SET estado = ?, desde = ? WHERE id = ?", dice, ahora, l["id"])
        hacer("INSERT INTO cambios(lugar, estado, hora, seguro, avisado) VALUES(?,?,?,?,?)", l["id"], dice, ahora, p, int(not l["estado"]))  # el primero que se sabe no es un cambio: no avisa


def repasar(mirar, traer):
    """Una cosa por vez, para no demorar la segunda opinión: un ejemplo nuevo, o el lugar que hace más que no se mira."""
    if m := hacer("SELECT * FROM muestras WHERE v IS NULL AND mal IS NULL ORDER BY id LIMIT 1"):
        return aprender_muestra(m[0], mirar)
    ahora = time.time()
    for l in como_dict("SELECT * FROM lugares WHERE coalesce(mirado, 0) < ? OR mirado > ? ORDER BY mirado LIMIT 1", ahora - CADA, ahora):
        try:
            r = ver_lugar(l, mirar, traer)
        except OSError:
            r = "", 0, "La cámara no manda imagen."
        seguir(l, *r, ahora)


def limpiar():
    """Lo que ya no hace falta. Los ejemplos marcados no se tocan."""
    for tabla, dias in (("miradas", 35), ("avisados", 35), ("cambios", 365)):
        hacer(f"DELETE FROM {tabla} WHERE hora < ?", time.time() - dias * 86400)


def nombre_limpio(texto, largo=40):
    return re.sub(r"[\s,_]+", " ", texto).strip()[:largo].strip()


def probar():
    global ARCHIVO, DATOS
    import tempfile
    antes = ARCHIVO, DATOS
    with tempfile.TemporaryDirectory() as d:
        ARCHIVO, DATOS = d + "/a.db", d
        assert hacer("SELECT * FROM marcas") == [] and not os.listdir(d)  # mirar no crea nada
        punto = lambda *v: [x / math.hypot(*v) for x in v]
        fondo, cerca, lejos = punto(1, 0, 0), punto(1, .3, 0), punto(0, 0, 1)
        fotos = {b"f": fondo, b"c": cerca, b"l": lejos}

        def mirar(b):
            if b not in fotos:
                raise OSError("rota")
            return 0, "", False, fotos[b]

        def ej(i, es, foto, que="person", nombre="", camara="c", s=.8, descartada=False):
            marcar({"id": i, "camera": camara, "label": que, "descartada": descartada, "data": {"top_score": s, "description": None}}, es, nombre, foto)
            pendientes(mirar)

        assert comparar(cerca, "c", "person", "x")[0] == 0
        ej("1", "", b"f")
        assert round(comparar(cerca, "c", "person", "x")[0], 2) == .33 and comparar(cerca, "otra", "person", "x")[0] == 0 and comparar(lejos, "c", "person", "x")[0] == 0 and comparar(fondo, "c", "person", "1")[0] == 0
        [ej(str(k), "", b"f") for k in range(2, 9)]
        assert comparar(cerca, "c", "person", "x")[0] == 1  # con tope
        ej("20", "person", b"c")  # una persona de verdad, más parecida que las falsas del fondo
        assert comparar(cerca, "c", "person", "x")[0] == 0 and comparar(fondo, "c", "person", "x")[0] == 1
        [ej(str(k), "person", b"f") for k in range(30, 37)]
        assert comparar(fondo, "c", "person", "x")[0] == 0, "contradictorias: no cambia nada"
        ej("1", "person", b"f")  # corregida: la misma marca, no otra
        assert len(hacer("SELECT id FROM marcas WHERE id = '1'")) == 1 and marca("1")["es"] == "person"
        ej("40", "", b"rota")
        assert marca("40") and not hacer("SELECT 1 FROM marcas WHERE v IS NULL AND foto IS NOT NULL")
        ej("41", "dog", b"l")  # dijo persona y era un perro: falsa para persona, verdadera para perro
        assert comparar(lejos, "c", "person", "x")[0] > 0 == comparar(lejos, "c", "dog", "x")[0]
        ej("42", "person", b"l", camara="d")
        assert comparar(lejos, "d", "person", "x") == (0, 1), "un acierto no afloja nada"
        ej("43", "person", b"l", camara="d", descartada=True)
        assert round(comparar(lejos, "d", "person", "x")[0], 2) == -.33  # esta se la había perdido
        [ej(f"5{k}", "dog", b"f", "dog", "Toby") for k in range(2)]
        assert nombre_de(fondo, "c", "dog", "x") is None  # pocos ejemplos
        ej("52", "dog", b"f", "dog", "Toby")
        assert nombre_de(fondo, "c", "dog", "x") == "Toby" and nombre_de(lejos, "c", "dog", "x") is None and nombre_de(fondo, "otra", "dog", "x") is None and nombre_de(fondo, "c", "car", "x") is None
        ej("53", "dog", b"f", "dog")  # otro perro igual, sin ese nombre: no se sabe cuál es
        assert nombre_de(fondo, "c", "dog", "x") is None and nombre_de(fondo, "c", "person", "x") is None
        for k in range(3):
            ej(f"6{k}", "", None, "ladrido", s=.6), ej(f"7{k}", "", None, "grito", s=.6)
        assert round(minimo_sonido("c", "ladrido"), 2) == .61 and minimo_sonido("c", "grito") == 0 and minimo_sonido("otra", "ladrido") == 0
        ej("63", "", None, "ladrido", s=.95)
        assert minimo_sonido("c", "ladrido") == .7
        ej("64", "ladrido", None, "ladrido", s=.55)
        assert minimo_sonido("c", "ladrido") == .55

        # lugares
        est, a, b, medio = ["abierto", "cerrado"], punto(1, 0, 0), punto(1, .3, 0), punto(1, .15, 0)
        de_dia = [(e, v, 0) for e, v in (("abierto", a), ("cerrado", b)) for _ in range(3)]
        assert estado_de(a, 0, de_dia, est)[0] == "abierto" and estado_de(b, 0, de_dia, est)[0] == "cerrado" and estado_de(a, 0, de_dia[1:], est)[0] == ""
        assert "Duda" in estado_de(medio, 0, de_dia, est)[2] and "No se parece" in estado_de(lejos, 0, de_dia, est)[2]
        assert "de noche" in estado_de(a, 1, de_dia + [("abierto", a, 1)] * 5, est)[2]  # de noche falta uno de los dos: no inventa
        assert estado_de(b, 0, de_dia + [("abierto", b, 0)], est)[0] == "cerrado" and estado_de(b, 0, de_dia + [("abierto", b, 0)] * 3, est)[0] == ""  # uno mal marcado no decide; contradictorios, no sabe
        assert examen(de_dia, est) == [6, 0, 0] and examen([("abierto", a, 0), ("cerrado", a, 0)] * 3, est)[0] == 0
        hacer("INSERT INTO lugares(nombre, camara, area, estados) VALUES('Portón', 'c', '[0,1,0,1]', ?)", json.dumps(est))
        t = 1000

        def pasan(*dichos, salto=CADA):
            nonlocal t
            for x in dichos:
                t += salto
                seguir(un_lugar(1), x, .9, "", t)
            return un_lugar(1)["estado"], len(hacer("SELECT 1 FROM cambios")), len(hacer("SELECT 1 FROM cambios WHERE NOT avisado"))

        assert pasan("abierto", "abierto") == ("", 0, 0) and pasan("abierto") == ("abierto", 1, 0)
        assert pasan("cerrado", "cerrado", "", "cerrado", "abierto", "cerrado", "cerrado", "") == ("abierto", 1, 0)  # no se sostuvo
        assert "no sé" in como_esta(un_lugar(1), t) and "Lo último seguro fue abierto" in como_esta(un_lugar(1), t) and "hace rato" in como_esta(un_lugar(1), t + 999)
        assert pasan("cerrado", "cerrado", "cerrado", salto=999)[0] == "abierto" and pasan("cerrado", "cerrado", "cerrado") == ("cerrado", 2, 1) and como_esta(un_lugar(1), t).startswith("cerrado, con 90 %")

        import cv2, numpy as np
        azar = np.random.default_rng(1)
        ancha = cv2.resize(azar.integers(0, 256, (90, 200, 3), np.uint8), (1600, 720), interpolation=cv2.INTER_CUBIC)
        jpg = lambda f: cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        assert recortar(ancha, [0, .5, 0, 1])[1] is False and recortar(cv2.cvtColor(cv2.cvtColor(ancha, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR), [0, .5, 0, 1])[1] is True and recortar(ancha, [0, .1, 0, 1], (100, 0))[0] is None
        camaras.guardar(d + "/ronda/g/mirando.json", [.2, .1, .3, .4])
        hacer("INSERT INTO lugares(nombre, camara, area, estados, donde) VALUES('Gira', 'g', '[0.4,0.6,0.4,0.6]', ?, '[0.2,0.1,0.3,0.4]')", json.dumps(est))
        hacer("INSERT INTO vistas(lugar, foto) VALUES(2, ?)", jpg(ancha[:, 100:1380]))
        x, y = ubicar(un_lugar(2), ancha[:, 160:1440])
        assert abs(x - 60) < 3 and abs(y) < 3  # volvió corrida: se la ubica igual
        centro = lambda f, c: recortar(f, [.4, .6, .4, .6], c)[0]
        dif = np.abs(abrir(centro(ancha[:, 100:1380], (0, 0))).astype(int) - abrir(centro(ancha[:, 160:1440], (x, y)))).mean()
        assert dif < 12, dif
        saca = lambda _: (0, "", False, a)
        for e in est * 3:
            hacer("INSERT INTO muestras(lugar, estado, hora, foto) VALUES(2, ?, 1, ?)", e, jpg(ancha[:, 100:1380]))
        for _ in range(6):
            repasar(saca, None)
        assert hacer("SELECT noche FROM vistas")[0][0] == 0 and len(ejemplos_de(2)) == 6 and "Duda" in ver_lugar(un_lugar(2), saca, lambda _: jpg(ancha[:, 160:1440]))[2]
        hacer("UPDATE muestras SET v = ? WHERE estado = 'cerrado'", guardado(b))
        assert ver_lugar(un_lugar(2), saca, lambda _: jpg(ancha[:, 160:1440]))[0] == "abierto"
        camaras.guardar(d + "/ronda/g/mirando.json", None)
        assert "moviendo" in ver_lugar(un_lugar(2), saca, None)[2]
        camaras.guardar(d + "/ronda/g/mirando.json", [.5, .1, .3, .4])
        assert "otro lado" in ver_lugar(un_lugar(2), saca, None)[2]
        assert nombre_limpio("  Mi,  auto_viejo ") == "Mi auto viejo"
        hacer("INSERT INTO miradas VALUES('v', 1, 0, 0)"), limpiar()
        assert not hacer("SELECT 1 FROM miradas") and marca("1")
        with open(ARCHIVO, "wb") as f:
            f.write(b"roto" * 999)
        for resto in ("-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(ARCHIVO + resto)
        assert hacer("SELECT * FROM marcas") == [] and anotar_aviso("x") is None  # roto: sin aprendido, pero sin frenar
        cuenta.clear(), ubicada.clear(), referencias.clear()
    ARCHIVO, DATOS = antes
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
