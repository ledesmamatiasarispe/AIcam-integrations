"""Motor: recibe el video de las cámaras, lo graba, reconoce y sigue lo que aparece, y guarda el historial.
Uso: motor.py | motor.py probar
Adentro corre go2rtc, que se conecta a cada cámara una sola vez y reparte el video. El puerto 5000 es solo para los otros contenedores: no pide ingreso."""
import base64, contextlib, faulthandler, functools, json, math, operator, os, re, secrets, select, shutil, socket, sqlite3, statistics, subprocess, sys, tempfile, threading, time, wave
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import camaras, mirada, oido, pisos, ronda

DATOS, GRABACIONES = "/datos/motor", "/grabaciones"
CADA = 5  # cuadros por segundo que se miran
QUE = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 15: "cat", 16: "dog", 5: "bus", 7: "truck", 14: "bird", 24: "backpack", 26: "handbag", 28: "suitcase"}  # número en el modelo: nombre en el historial
OTROS, CONFIRMA_OTROS = {"bus", "truck", "bird", "backpack", "handbag", "suitcase"}, .8  # solo si se prenden en Grabación y detección. Con estos se equivoca más: se registran solo si aparecen o se mueven, y nunca avisan
AJUSTES = {"todo": 3, "movimiento": 7, "personas": 30, "sensibilidad": 30, "caras": 1, "sonidos": 1, "otros": 0}  # días que se guarda cada cosa, y lo que se elige en Grabación y detección
MINIMO, CONFIRMA, SEVA, QUIETO, GIRO, CALLADA = .5, .7, 8, 10, .35, 45  # seguridad para mirar y para registrar; segundos sin verlo y sin moverse; parte de la imagen que cambia si gira la cámara; segundos sin terminar un tramo para dar por trabada la grabación
RELOJ = "-use_wallclock_as_timestamps 1"  # la hora la pone esta PC: hay cámaras que cambian la suya de golpe, y la grabación quedaba esperando para siempre
ENTERA = 8  # cada cuántos segundos la segunda mirada ve la imagen entera de cada cámara. Tarda cerca de uno por imagen: con cuatro cámaras ocupa media placa
BUSCA = {"cat": .5, "dog": .5, "person": .7}  # lo que se le cree a la segunda mirada. Vehículos no: de noche vio una bicicleta con .81 donde no había
AUTOS = {"car", "motorcycle"}  # lo que puede avisar si se detiene en un lugar pintado. shortcut: una camioneta que el modelo toma por camión no cuenta, sumar truck si hace falta
LIBRE = 20 << 30  # espacio que siempre tiene que quedar en el disco
HABLA, HABLA_PESO = 30, 1_000_000  # segundos y bytes de un mensaje para el parlante


def ajustes():
    return {**AJUSTES, **camaras.leer("/datos/ajustes.json")}


def vistas(todas):
    """{nombre: (título, configuración, si es el lente fijo)}: las de dos lentes se ven como dos."""
    r = {}
    for n, c in todas.items():
        r[n] = (c["titulo"] + (" móvil" if c["dos_lentes"] else ""), c, False)
        if c["dos_lentes"]:
            r[n + "_fija"] = (c["titulo"] + " fija", c, True)
    return r


def para_go2rtc(todas, entorno=os.environ):
    """Configuración de go2rtc. Lleva claves: se escribe solo adentro del contenedor."""
    fuentes = {}
    for n, c in todas.items():
        if c["telefono"]:  # sin fuente: el video lo trae avisos.py cuando el teléfono lo manda
            fuentes[n], fuentes[n + "_vivo"] = [], [f"ffmpeg:{n}#video=copy#audio=aac"]
            continue
        usuario = entorno[c["usuario"]] if c.get("usuario") else "admin"
        completa = lambda url: url.replace("{host}", entorno[c["host"]]).replace("{usuario}", quote(usuario, safe="")).replace("{clave}", quote(entorno[c["clave"]], safe=""))
        video = completa(c["video"])
        if c["habla"]:
            fuentes[n + "_habla"] = [completa(c["habla"][1])]  # aparte del video: se conecta solo mientras alguien habla
        if not c["dos_lentes"]:
            fuentes[n] = [video + "#media=video" * (not c["sonido"])]
            fuentes[n + "_vivo"] = [f"ffmpeg:{n}#video=copy" + "#audio=aac" * c["sonido"]]  # los navegadores no entienden el sonido de la cámara; aparte, porque en la misma se mezclaban los videos
            continue
        fuentes[n + "_doble"] = [video]
        if c["video_fija"]:
            fuentes[n + "_otra"] = [completa(c["video_fija"])]
            partes = ((n, "_doble", ""), (n + "_fija", "_otra", ""))
        else:
            partes = ((n, "_doble", "crop=iw:ih/2:0:ih/2,"), (n + "_fija", "_doble", "crop=iw:ih/2:0:0,"))
        for vista, de, corte in partes:  # la placa de video separa los dos lentes y los pasa a un formato que todos los navegadores entienden
            fuentes[vista] = [f"exec:ffmpeg -hide_banner -loglevel error -hwaccel vaapi -hwaccel_output_format vaapi -rtsp_transport tcp -timeout 10000000 {RELOJ} "
                              f"-i rtsp://127.0.0.1:8554/{n}{de} -vf {corte}scale_vaapi=1536:{round(768 * c['alto'] / c['ancho']) * 2}:format=nv12 -c:v h264_vaapi -b:v 1500k -maxrate 2500k -bf 0 -g 24 "
                              "-c:a aac -ar 16000 -rtsp_transport tcp -f rtsp {output}"]
    return {"api": {"listen": ":1984"}, "rtsp": {"listen": "127.0.0.1:8554"}, "webrtc": {"listen": ""}, "srtp": {"listen": ""}, "log": {"level": "warn"}, "streams": fuentes}


class Historial:
    def __init__(s, ruta):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        s.db, s.candado = sqlite3.connect(ruta, check_same_thread=False), threading.Lock()
        s.db.row_factory = sqlite3.Row
        s.db.executescript("""PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS eventos(id TEXT PRIMARY KEY, camara TEXT, que TEXT, nombre TEXT, desde REAL, hasta REAL, visto REAL, seguridad REAL, nota TEXT, descartada INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS por_hora ON eventos(desde);
            CREATE TABLE IF NOT EXISTS tramos(ruta TEXT PRIMARY KEY, camara TEXT, desde REAL, hasta REAL, movimiento INTEGER);
            CREATE INDEX IF NOT EXISTS por_camara ON tramos(camara, desde);
            CREATE TABLE IF NOT EXISTS guardados(id INTEGER PRIMARY KEY, camara TEXT, desde REAL, hasta REAL, nombre TEXT, evento TEXT UNIQUE);""")
        s.hacer("CREATE TABLE IF NOT EXISTS casos(id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT, notas TEXT DEFAULT '', creado REAL)")  # sin repetir números: uno nuevo no hereda nada de uno borrado
        if "caso" not in [x["name"] for x in s.hacer("PRAGMA table_info(guardados)")]:
            s.hacer("ALTER TABLE guardados ADD COLUMN caso INTEGER")
        if "zonas" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN avisa INTEGER")
            s.hacer("ALTER TABLE eventos ADD COLUMN zonas TEXT")
        if "estuvo" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN estuvo TEXT")  # {lugar pintado: segundos seguidos}
        if "celdas" not in [x["name"] for x in s.hacer("PRAGMA table_info(tramos)")]:
            s.hacer("ALTER TABLE tramos ADD COLUMN celdas BLOB")
        if "todas" not in [x["name"] for x in s.hacer("PRAGMA table_info(tramos)")]:
            s.hacer("ALTER TABLE tramos ADD COLUMN todas BLOB")
        if "caja" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN caja TEXT")
        if "foto" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN foto REAL")  # de qué momento es la foto
        if "revisado" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN revisado INTEGER DEFAULT 0")
            s.hacer("UPDATE eventos SET revisado = 1")  # lo de antes no cuenta como pendiente
        if "era" not in [x["name"] for x in s.hacer("PRAGMA table_info(eventos)")]:
            s.hacer("ALTER TABLE eventos ADD COLUMN era TEXT")  # lo que había dicho el detector, si una persona lo corrigió
        s.hacer("UPDATE eventos SET hasta = visto WHERE hasta IS NULL")  # quedaron abiertos si se cortó la luz

    def hacer(s, orden, *datos):
        with s.candado, s.db:
            return s.db.execute(orden, datos).fetchall()

    def eventos(s, q):
        """Con los mismos filtros y la misma forma que Frigate, que es lo que ya entienden la ronda, los avisos y las páginas."""
        donde, datos = ["1"], []
        for clave, columna in (("cameras", "camara"), ("labels", "que"), ("sub_labels", "nombre")):
            if q.get(clave, "all") != "all":
                v = q[clave].split(",")
                donde.append(f"{columna} IN ({','.join('?' * len(v))})")
                datos += v
        for clave, cond in (("after", "desde > ?"), ("before", "desde < ?")):
            if q.get(clave):
                donde.append(cond)
                datos.append(float(q[clave]))
        if q.get("id"):
            donde.append("id = ?")
            datos.append(q["id"])
        if "ids" in q:
            donde.append("id IN (SELECT value FROM json_each(?))")
            datos.append(json.dumps(q["ids"].split(",")))
        if q.get("zona"):
            donde.append("EXISTS (SELECT 1 FROM json_each(zonas) WHERE value = ?)")
            datos.append(q["zona"])
        de, a = q.get("de"), q.get("a")
        if de or a:  # una franja del día; si termina antes de lo que empieza, cruza la medianoche
            de, a, hora = de or "00:00", a or "24:00", "strftime('%H:%M', desde, 'unixepoch', 'localtime')"
            donde.append(f"({hora} >= ? {'AND' if de < a else 'OR'} {hora} < ?)")
            datos += [de, a]
        if q.get("sinver") == "1":
            donde.append("revisado = 0")
        if q.get("in_progress") == "1":
            donde.append("hasta IS NULL")
        if q.get("descartadas") == "0":
            donde.append("descartada = 0")
        filas = s.hacer(f"SELECT *, id IN (SELECT evento FROM guardados) AS guardado FROM eventos WHERE {' AND '.join(donde)} ORDER BY desde DESC LIMIT ?", *datos, min(int(q.get("limit") or 100), 500))
        return [{"id": f["id"], "camera": f["camara"], "label": f["que"], "era": f["era"], "sub_label": f["nombre"], "start_time": f["desde"], "end_time": f["hasta"],
                 "descartada": bool(f["descartada"]), "guardado": bool(f["guardado"]), "revisado": bool(f["revisado"]), "caja": json.loads(f["caja"] or "null"), "foto": f["foto"], "avisa": f["avisa"] and bool(f["avisa"] > 0), "zonas": json.loads(f["zonas"] or "[]"), "estuvo": json.loads(f["estuvo"] or "{}"), "data": {"top_score": f["seguridad"], "description": f["nota"]}} for f in filas]


def cerca(a, b):
    """Qué tan lejos están dos cajas, en tamaños de caja. Menos de 1: puede ser lo mismo un instante después."""
    lado = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1], 1)
    return math.dist(((a[0] + a[2]) / 2, (a[1] + a[3]) / 2), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) / lado


class Seguidor:
    """Reconoce que lo que se ve ahora es lo mismo que se vio recién."""

    def __init__(s):
        s.objetos = []

    def pasar(s, vistas, ahora):
        """vistas: [(qué, seguridad, caja)]. Devuelve los objetos que se fueron."""
        parejas = sorted((cerca(o["caja"], v[2]), i, j) for i, o in enumerate(s.objetos) for j, v in enumerate(vistas) if o["que"] == v[0])
        con, usadas = set(), set()
        for d, i, j in parejas:
            o = s.objetos[i]
            # de lo que se perdió recién se acepta que esté más lejos: caminó, o giró la cámara
            if d < (.8 if ahora - o["visto"] < .5 else 2) and i not in con and j not in usadas:
                con.add(i), usadas.add(j)
                _, seguro, caja = vistas[j]
                o["puntos"].append(seguro)
                o.update(caja=caja, visto=ahora, ahora=seguro)
                if cerca(o["ancla"], caja) > .2:
                    o.update(ancla=caja, quieto=ahora)
        for j, (que, seguro, caja) in enumerate(vistas):
            if j not in usadas:
                s.sumar(que, seguro, caja, ahora)
        for o in s.objetos:
            if len(o["puntos"]) >= 3:
                o["seguridad"] = max(o["seguridad"], statistics.median(o["puntos"]))
        fuera = [o for o in s.objetos if ahora - o["visto"] > SEVA]
        s.objetos = [o for o in s.objetos if ahora - o["visto"] <= SEVA]
        return fuera

    def sumar(s, que, seguro, caja, ahora):
        s.objetos.append(dict(id=f"{ahora:.3f}-{secrets.token_hex(3)}", que=que, desde=ahora, visto=ahora, puntos=deque([seguro], 10), ahora=seguro, caja=caja, ancla=caja,
                              quieto=ahora, seguridad=0, registrado=False, nombre=None, mejor=0, foto=None, caras=0, votos=[], anotado=ahora))


class Movimiento:
    """Dónde cambió la imagen. Si cambia casi toda es que giró la cámara o se prendió una luz: eso no es movimiento.
    Aprende solo qué partes se mueven siempre, como un árbol, y deja de prestarles atención. Lo de un rato lo olvida en unos minutos.
    Lo que se movió seguido se recuerda DURA días desde la última vez, aunque se apague el sistema: si el árbol crece o lo podan, se corrige solo. Donde hay alguien no aprende eso."""
    APRENDE, OLVIDA, NUEVO, FRENA = 20, 600, .5, 2  # segundos; desde cuánto se toma como fuera de lo habitual; y segundos hasta que la imagen se asienta después de girar
    RATO, SEGUIDO, DURA = 10, .6, 86400  # segundos que se juntan; en qué parte de los últimos OLVIDA segundos tiene que haberse movido; y cuánto se recuerda. Medido el 30/12/2026 con 15 horas de un día de viento: en el patio ignora un cuarto de la imagen en promedio; con .2, que ignoraba el 71 %, quedaba tapado casi todo

    def __init__(s, mueve=False, archivo=None):
        import numpy as np
        s.archivo, s.alguien, s.n, s.junto = archivo, False, 0, np.zeros((18, 32), bool)  # alguien: lo pone la Vista si hay una persona o un animal
        s.atenta = False  # si esa cámara tiene apagado ignorar: atiende todo, pero sigue aprendiendo por si lo vuelven a prender
        s.fondo, s.habitual, s.celdas, s.todas = None, None, 0, 0  # celdas: dónde se mueve algo ahora fuera de lo habitual, un bit por cada lugar de la grilla. todas: también lo habitual
        s.mueve, s.antes, s.falta, s.vistas = mueve, None, 0, deque(maxlen=20)  # si la cámara gira; el cuadro anterior; cuadros que faltan para que se asiente; y lo habitual de cada lugar adonde mira: [imagen, habitual, cuánto se movió hace poco, última vez que se movió seguido]
        s.vista = s.nueva(np.zeros((180, 320), np.float32))  # shortcut: si la cámara es fija hay una sola; si la corren de lugar, lo aprendido queda mal hasta DURA
        try:
            with np.load(archivo) as a:
                s.vistas.extend([g.astype(np.float32), np.zeros((18, 32), np.float32), poco, ultima] for g, poco, ultima in zip(a["imagen"], a["poco"], a["ultima"]))
            s.vista = s.vistas[-1]
        except Exception as x:  # sin eso, o si quedó roto, aprende de nuevo
            if archivo and not isinstance(x, FileNotFoundError):
                print("lo habitual:", archivo, type(x).__name__, x, flush=True)

    def nueva(s, g):
        import numpy as np
        return [g, np.zeros((18, 32), np.float32), np.zeros((18, 32), np.float32), np.zeros((18, 32))]

    def aprender(s, g, ahora):
        """Junta lo de RATO segundos y anota dónde se mueve seguido."""
        import numpy as np
        s.junto |= ahora
        s.n += 1
        if s.n % (s.RATO * CADA):
            return
        if not s.alguien:
            s.vista[0] = g  # la luz cambia de a poco: así sigue reconociendo el lugar
            s.vista[2] += (s.junto - s.vista[2]) * s.RATO / s.OLVIDA
            s.vista[3][s.vista[2] > s.SEGUIDO] = time.time()
        s.alguien, s.junto[:] = False, False
        if s.archivo and not s.n % (300 * CADA):
            todas = list(s.vistas) if s.mueve else [s.vista]
            with open(s.archivo + ".nuevo", "wb") as f:
                np.savez_compressed(f, imagen=np.uint8([v[0] for v in todas]), poco=[v[2] for v in todas], ultima=[v[3] for v in todas])
            os.replace(s.archivo + ".nuevo", s.archivo)

    def corrida(s, gris):
        """Si la imagen entera se corrió junta desde el cuadro anterior: gira la cámara, aunque sea despacio."""
        import cv2, numpy as np
        antes, s.antes = s.antes, gris
        p = cv2.goodFeaturesToTrack(antes, 80, .02, 12) if antes is not None else None
        if p is None or len(p) < 12:
            return False
        q, bien, _ = cv2.calcOpticalFlowPyrLK(antes, gris, p, None, winSize=(21, 21), maxLevel=3)
        v = (q - p)[bien[:, 0] == 1][:, 0]
        if len(v) < 8:
            return False
        medio = np.median(v, 0)
        cuanto = np.hypot(*medio)
        return bool(cuanto > 1 and (np.hypot(*(v - medio).T) < max(1, .25 * cuanto)).mean() > .5)

    def recordar(s, g):
        """Lo habitual de ese lugar, si la cámara ya miró ahí; si no, nada."""
        import cv2, numpy as np
        for k, v in enumerate(s.vistas):
            if np.corrcoef(v[0].ravel(), g.ravel())[0, 1] > .7 and max(map(abs, cv2.phaseCorrelate(v[0], g)[0])) < 8:
                del s.vistas[k]
                break
        else:
            v = s.nueva(g)
        v[0] = g
        s.vistas.append(v)
        s.vista = v
        return v[1]

    def sabido(s):
        """Cuánto se espera que se mueva cada lugar de la grilla, de 0 a 1. Desde 1 - NUEVO, lo que se mueva ahí no llama la atención."""
        import numpy as np
        return np.zeros((18, 32), np.float32) if s.atenta else np.where(time.time() - s.vista[3] < s.DURA, 1, s.habitual)

    def ignora(s):
        """La grilla de lugares que ahora no llaman la atención, o None si la imagen todavía no se asentó."""
        return None if s.habitual is None or s.falta else s.sabido() >= 1 - s.NUEVO

    def pasar(s, gris, minimo):
        """gris: 320 x 180. Devuelve (cajas de 0 a 1 con movimiento fuera de lo habitual, primero lo más llamativo, si está girando)."""
        import cv2, numpy as np
        g, s.celdas, s.todas = cv2.GaussianBlur(gris, (5, 5), 0).astype(np.float32), 0, 0
        cambio = None if s.fondo is None else cv2.dilate((cv2.absdiff(g, s.fondo) > 25).astype(np.uint8), None)
        if s.mueve and s.corrida(gris) or cambio is None or cambio.mean() > GIRO:
            s.fondo, s.habitual, s.falta = g, np.zeros((18, 32), np.float32), s.FRENA * CADA if s.mueve else 0
            s.junto[:] = False
            return [], True
        if s.falta:
            s.fondo, s.falta = g, s.falta - 1
            if not s.falta:
                s.habitual = s.recordar(g)
            return [], True
        cv2.accumulateWeighted(g, s.fondo, .05)
        alto, ancho = gris.shape
        cajas = [cv2.boundingRect(c) for c in cv2.findContours(cambio, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0] if cv2.contourArea(c) > minimo]
        ahora, raras, nuevas = np.zeros(s.habitual.shape, bool), np.zeros(s.habitual.shape, bool), []
        habitual = s.sabido()
        for x, y, w, h in cajas:
            celdas = np.s_[y // 10:-(-(y + h) // 10), x // 10:-(-(x + w) // 10)]
            ahora[celdas] = True
            if (nuevo := 1 - float(habitual[celdas].mean())) > s.NUEVO:
                raras[celdas] = True
                nuevas.append((nuevo * math.sqrt(w * h), (x / ancho, y / alto, (x + w) / ancho, (y + h) / alto)))
        s.celdas, s.todas = (int.from_bytes(np.packbits(k).tobytes()) for k in (raras, ahora))
        s.habitual += np.where(ahora, (1 - s.habitual) / (s.APRENDE * CADA), -s.habitual / (s.OLVIDA * CADA))
        s.aprender(g, ahora)
        return [c for _, c in sorted(nuevas, reverse=True)], False


def mascara(izquierda, derecha, arriba, abajo):
    """Las celdas de Movimiento que toca un rectángulo de 0 a 1."""
    import numpy as np
    m = np.zeros((18, 32), bool)
    m[int(arriba * 18):math.ceil(abajo * 18), int(izquierda * 32):math.ceil(derecha * 32)] = True
    return int.from_bytes(np.packbits(m).tobytes())


def linea(historial, camara, desde, hasta, paso=900):
    """Para la línea de tiempo: segundos grabados y con movimiento en cada cuarto de hora, y lo que se detectó."""
    grabado, movido = ([0] * math.ceil((hasta - desde) / paso) for _ in range(2))
    for t in historial.hacer("SELECT desde, hasta, movimiento FROM tramos WHERE camara = ? AND desde >= ? AND desde < ?", camara, desde, hasta):
        k, dura = int((t["desde"] - desde) // paso), t["hasta"] - t["desde"]
        grabado[k] += dura
        movido[k] += dura * bool(t["movimiento"])
    eventos = historial.hacer("SELECT id, que, desde, coalesce(hasta, visto) AS hasta FROM eventos WHERE camara = ? AND descartada = 0 AND desde >= ? AND desde < ? ORDER BY desde", camara, desde, hasta)
    return {"grabado": [round(v) for v in grabado], "movido": [round(v) for v in movido], "eventos": [dict(e) for e in eventos]}


def estadisticas(historial, camara, dias, ahora, a, nombres):
    """Detecciones ya sumadas de los últimos días, hoy incluido. camara vacía: todas. a: los ajustes."""
    if dias not in (1, 7, 30) or camara and camara not in nombres:
        raise ValueError("no existe esa cámara o ese período")
    y, m, d, *reloj = time.localtime(ahora)[:6]
    momento = lambda atras, reloj=(0, 0, 0): time.mktime((y, m, d - atras, *reloj, 0, 0, -1))
    limite, desde, antes, nombres = ahora - 86400 * a["personas"], momento(dias - 1), momento(2 * dias - 1), [camara] if camara else list(nombres)
    fecha, suya = "date(desde, 'unixepoch', 'localtime')", "(? = '' OR camara = ?)"
    # desde el límite: antes solo queda lo que alguien guardó
    contar = lambda grupo, desde, hasta, descartada=0: {f[0]: f[1] for f in historial.hacer(
        f"SELECT {grupo}, count(*) FROM eventos WHERE desde >= ? AND desde <= ? AND descartada = ? AND {suya} GROUP BY 1 ORDER BY 1", max(desde, limite), hasta, descartada, camara, camara)}
    primeros = {f[0]: f[1] for f in historial.hacer(f"SELECT camara, min(desde) FROM eventos WHERE {suya} GROUP BY 1", camara, camara)}
    for n in nombres:
        if (t := historial.hacer("SELECT min(desde) FROM tramos WHERE camara = ?", n)[0][0]) is not None:
            primeros[n] = min(t, primeros.get(n, t))
    # se puede comparar si todas las cámaras ya estaban, nada se borró por viejo y ningún día quedó vacío (sistema apagado)
    completo = antes >= limite and primeros and all(primeros[n] <= antes for n in nombres if n in primeros) and historial.hacer(f"SELECT count(DISTINCT {fecha}) FROM eventos WHERE desde >= ? AND desde < ?", antes, desde)[0][0] == dias
    lugares = {}
    for lugar, dia, n in historial.hacer(f"SELECT z.value, {fecha}, count(*) FROM eventos, json_each(eventos.zonas) z WHERE que = 'person' AND descartada = 0 AND desde >= ? AND desde <= ? AND {suya} GROUP BY 1, 2 ORDER BY 1, 2", max(desde, limite), ahora, camara, camara):
        lugares.setdefault(lugar, {})[dia] = n
    todo = max(desde, ahora - 86400 * a["todo"])  # más atrás ya se borró lo quieto: el porcentaje daría de más
    return {"desde": desde, "inicio": max(min(primeros.values()), limite) if primeros else None, "que": contar("que", desde, ahora), "dias": contar(fecha, desde, ahora), "horas": contar("strftime('%H', desde, 'unixepoch', 'localtime')", desde, ahora),
            "camaras": contar("camara", desde, ahora), "falsas": contar("camara", desde, ahora, 1), "antes": contar("que", antes, momento(dias, reloj)) if completo else None, "antes_desde": antes, "lugares": lugares, "dias_movimiento": min(a["todo"], dias),
            "movimiento": {f[0]: [round(f[1]), round(f[2])] for f in historial.hacer(f"SELECT camara, sum(hasta - desde), sum((hasta - desde) * (movimiento > 0)) FROM tramos WHERE camara IN ({','.join('?' * len(nombres))}) AND desde >= ? GROUP BY 1", *nombres, todo)}}


def cuadros(historial, camara, hora, area):
    """Esa parte de la imagen en tres momentos del tramo grabado más cercano a esa hora, o nada si no hay."""
    import numpy as np
    t = historial.hacer("SELECT ruta FROM tramos WHERE camara = ? AND hasta > ? AND desde < ? ORDER BY abs((desde + hasta) / 2 - ?) LIMIT 1", camara, hora - 15, hora + 15, hora)
    if not t:
        return []
    x0, x1, y0, y1 = area
    p = subprocess.run(["ffmpeg", "-v", "error", "-threads", "2", "-i", f"{GRABACIONES}/{t[0]['ruta']}", "-an", "-vf", f"fps=1/3,crop=max(iw*{x1 - x0:.4f}\\,16):max(ih*{y1 - y0:.4f}\\,16):iw*{x0:.4f}:ih*{y0:.4f},scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-frames:v", "3", "-f", "image2pipe", "-c:v", "ppm", "-"], capture_output=True, timeout=20).stdout
    r = []
    while p:  # P6, ancho y alto, 255, y los colores
        _, tam, _, resto = p.split(b"\n", 3)
        ancho, alto = map(int, tam.split())
        r.append(np.frombuffer(resto, np.uint8, ancho * alto * 3).reshape(alto, ancho, 3)[:, :, ::-1])
        p = resto[ancho * alto * 3:]
    return r


def cuanto_cambio(antes, despues):
    """Qué parte de la imagen quedó distinta, de 0 a 1. Compara varias de cada lado y cuenta solo lo distinto en todas, para que no molesten las hojas; y no cuenta los cambios de luz."""
    import cv2, numpy as np
    k = 160 / max(antes[0].shape[:2])
    lisa = lambda x: cv2.GaussianBlur(cv2.resize(cv2.cvtColor(x, cv2.COLOR_BGR2GRAY), None, fx=k, fy=k, interpolation=cv2.INTER_AREA), (5, 5), 0).astype(np.float32)
    a, b = [lisa(x) for x in antes], [lisa(x) for x in despues]
    distinto = np.min([np.abs(y - x - np.median(y - x)) for x in a for y in b], axis=0) > 22
    return float(cv2.morphologyEx(distinto.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)).mean())


def cuadrado(caja, ancho, alto, minimo, veces):
    """Pedazo cuadrado de la imagen alrededor de una caja: (x, y, lado)."""
    x0, y0, x1, y1 = caja
    lado = int(min(max(veces * max(x1 - x0, y1 - y0), minimo), alto))
    return int(min(max((x0 + x1 - lado) / 2, 0), ancho - lado)), int(min(max((y0 + y1 - lado) / 2, 0), alto - lado)), lado


def cubierto(caja, zonas):
    return any(x <= caja[0] and y <= caja[1] and x + k >= caja[2] and y + k >= caja[3] for x, y, k in zonas)


def dentro(a, b):
    """Qué parte de la caja a queda adentro de b."""
    return max(min(a[2], b[2]) - max(a[0], b[0]), 0) * max(min(a[3], b[3]) - max(a[1], b[1]), 0) / max((a[2] - a[0]) * (a[3] - a[1]), 1)


def cortada(caja, zona, ancho, alto):
    """Si algo sigue más allá del pedazo de imagen que se miró: es una parte, no la cosa entera."""
    (x0, y0, x1, y1), (x, y, lado) = caja, zona
    m = .015 * lado
    return x > 0 and x0 < x + m or y > 0 and y0 < y + m or x + lado < ancho and x1 > x + lado - m or y + lado < alto and y1 > y + lado - m


def sin_partes(vistas, objetos):
    """vistas: [(qué, seguridad, caja, si está cortada)]. Que la cabeza y un brazo de alguien muy cerca no cuenten como dos personas."""
    r = ronda.juntar([v[:3] for v in vistas if not v[3]])
    for que, seguro, caja in ronda.juntar([v[:3] for v in vistas if v[3]]):
        if any(q[0] == que and dentro(caja, q[2]) >= .6 for q in r):
            continue
        o = next((o for o in objetos if o["que"] == que and dentro(caja, o["caja"]) >= .6), None)
        if not o:
            r.append((que, seguro, caja))
        elif not any(q[0] == que and max(dentro(q[2], o["caja"]), dentro(o["caja"], q[2])) >= .6 for q in r):
            r.append((que, seguro, o["caja"]))  # es una parte de lo que ya se seguía
    return r


class Vista(threading.Thread):
    """Mira el video de una cámara y graba lo que pasa."""

    def __init__(s, nombre, titulo, c, historial, caras):
        super().__init__(daemon=True)
        s.nombre, s.titulo, s.c, s.historial, s.caras = nombre, titulo, c, historial, caras
        s.ancho, s.alto = c["ancho"], c["alto"]
        s.cuadro, s.hora, s.seguidor, s.mov, s.zonas, s.movidas, s.activos = None, 0, Seguidor(), Movimiento(bool(c.get("ruta")) and nombre in ronda.CAMARAS, f"{DATOS}/habitual-{nombre}.npz"), [], [], []
        s.movido = deque(maxlen=CADA * 120)  # (hora, celdas, todas) de los cuadros con movimiento, para saber qué tramos guardar más días
        s.lento, s.grabado, s.entera = 0, time.time(), 0  # entera: cuándo la segunda mirada vio toda la imagen
        s.pedido, s.hallado, s.giro, s.preguntado, s.hallo, s.lugares, s.miradas = None, None, 0, 0, 0, deque(maxlen=200), deque()  # para la segunda mirada: qué mirar, qué encontró, y las horas de todo eso
        s.sabidos = deque(maxlen=50)  # (qué, caja) de los OTROS que estuvieron quietos: si se tapan y vuelven a verse, no son nuevos

    def lugar(s, caja):
        """Dónde pisa, de 0 a 1: en la imagen si la cámara está fija; en la del entorno si gira. None si en este momento no se sabe hacia dónde mira."""
        x, y = min(max((caja[0] + caja[2]) / 2 / s.ancho, 0), 1), min(max(caja[3] / s.alto, 0), 1)
        if not (s.c["ruta"] and s.nombre in ronda.CAMARAS):
            return x, y
        v = ronda.leer_json(f"{ronda.DATOS}/ronda/{s.nombre}/mirando.json")
        return (v[0] + x * v[1], v[2] + y * v[3]) if v else None

    def zonificar(s, o, ahora):
        """Junta por qué zonas pasó, cuánto se quedó en cada una y si corresponde avisar: 1 fuera del horario general, -1 lo deciden solo los lugares pintados por donde pasó, None todavía no se sabe."""
        if s.nombre not in pisos_vivos["pintado"]:
            o["avisa"] = 1
        elif p := s.lugar(o["caja"]):
            cuenta = o["que"] not in AUTOS or s.vino(o)  # siempre, no solo sobre lo pintado: llega desde afuera
            lugar = pisos.en(pisos_vivos, s.nombre, *p)
            nombre, (antes, seguidas) = lugar["nombre"] if lugar else "", o.get("pisa", ("", 0))
            o["pisa"] = nombre, seguidas + 1 if nombre == antes else 1
            if o["pisa"][1] == 3:  # tres miradas seguidas: pasar pegado al límite no alcanza
                o["afuera"] = o.get("afuera") or not nombre
                if nombre and nombre not in o.setdefault("zonas", []):
                    o["zonas"].append(nombre)
            if o["pisa"][1] >= 3:
                if o.get("entro", ("",))[0] != nombre:
                    o["entro"] = nombre, ahora
                if nombre and cuenta:  # shortcut: si se lo deja de ver SEVA segundos, la cuenta empieza de nuevo
                    lleva = ahora - (max(o["entro"][1], o["quieto"]) if o["que"] in AUTOS else o["entro"][1])
                    o.setdefault("estuvo", {})[nombre] = max(o.get("estuvo", {}).get(nombre, 0), round(lleva))
            o["avisa"] = 1 if o.get("afuera") else -1

    def vino(s, o):
        """Si un auto se movió desde que se lo ve: el que ya estaba estacionado no cuenta, ni el que se corrió en la imagen porque giró la cámara."""
        if o.get("giro") != s.giro or "base" not in o:
            o.update(giro=s.giro, base=o["caja"])
        elif cerca(o["base"], o["caja"]) > .5:
            o["vino"] = True
        return o.get("vino")

    def sabido(s, o):
        return any(que == o["que"] and cerca(caja, o["caja"]) < .5 for que, caja in s.sabidos)

    def llego(s, o, ahora):
        """Para OTROS: si apareció o se está moviendo. No cuenta lo que ya estaba, ni lo que se corrió en la imagen porque giró la cámara."""
        if o.get("giro") != s.giro:
            va, o["giro"], o["base"] = "base" not in o and ahora - s.giro > QUIETO and not s.sabido(o), s.giro, o["caja"]
        else:
            va = cerca(o["base"], o["caja"]) > .5
        if ahora - o["quieto"] > QUIETO:  # se termina acá: si no, algo apoyado para siempre guardaría todo el video
            s.cerrar(o)
            o.update(llego=False, base=o["caja"])
        elif va and not o.get("llego") and any(dentro(o["caja"], k) for _, k in s.lugares):  # sin movimiento ahí, fue la luz o un error
            o.update(llego=True, desde=ahora)
        return o.get("llego")

    def run(s):
        while True:
            try:
                s.mirar()
            except Exception as x:
                print(time.strftime("%H:%M:%S"), s.nombre, type(x).__name__, x, flush=True)
            for o in s.seguidor.objetos:
                s.cerrar(o)
            s.seguidor, s.activos = Seguidor(), []
            time.sleep(5)

    def mirar(s):
        import numpy as np
        p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-hwaccel", "vaapi", "-hwaccel_output_format", "vaapi", *s.c["entrada"].split(), "-i", f"rtsp://127.0.0.1:8554/{s.nombre}",
                              "-an", "-vf", f"fps={CADA},scale_vaapi={s.ancho}:{s.alto}:format=nv12,hwdownload,format=nv12", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        ultimo, nuevo, listo = [None], threading.Condition(), [False]

        def leer():  # aparte, para mirar siempre el cuadro más nuevo aunque haya mucho trabajo
            largo = s.ancho * s.alto * 3 // 2
            while len(b := p.stdout.read(largo)) == largo:
                with nuevo:
                    ultimo[0] = b
                    nuevo.notify()
            with nuevo:
                listo[0] = True
                nuevo.notify()

        threading.Thread(target=leer, daemon=True).start()
        n, empezo = 0, time.time()
        try:
            while True:
                with nuevo:
                    if not nuevo.wait_for(lambda: ultimo[0] or listo[0], 30):
                        return
                    b, ultimo[0] = ultimo[0], None
                if not b:
                    return
                s.cuadro, s.hora = np.frombuffer(b, np.uint8).reshape(s.alto * 3 // 2, s.ancho), time.time()
                if s.hora - empezo > 8:  # al conectarse, los primeros cuadros pueden venir rotos
                    s.pasar(s.cuadro, s.hora, n % CADA == 0)
                    s.lento = .95 * s.lento + .05 * (time.time() - s.hora)
                n += 1
        finally:
            p.kill()
            p.wait()

    def pasar(s, nv12, ahora, completa):
        """completa: mirar toda la imagen y no solo donde algo se mueve."""
        import cv2
        a = ajustes_vivos
        s.mov.atenta = s.nombre in a.get("atentas", ())
        s.movidas, girando = s.mov.pasar(cv2.resize(nv12[:s.alto], (320, 180), interpolation=cv2.INTER_AREA), a["sensibilidad"])
        if s.mov.todas:
            s.movido.append((ahora, s.mov.celdas, s.mov.todas))
        if girando:
            s.giro = ahora
            if s.mov.mueve:
                s.sabidos.clear()
        s.segunda(nv12, ahora)
        zonas = [((s.ancho - s.alto) * k // 2, 0, s.alto) for k in range(3)] if completa else []
        interes = [o["caja"] for o in s.seguidor.objetos if o["que"] not in OTROS and (ahora - o["quieto"] < QUIETO or girando)][:3]
        interes += [(x0 * s.ancho, y0 * s.alto, x1 * s.ancho, y1 * s.alto) for x0, y0, x1, y1 in s.movidas[:2]]
        for caja in interes:
            z = cuadrado(caja, s.ancho, s.alto, 320, 1.6)
            if not cubierto(caja, [q for q in zonas if q[2] <= 1.3 * z[2]]):
                zonas.append(z)
        s.zonas = zonas
        if not zonas:
            return
        color = cv2.cvtColor(nv12, cv2.COLOR_YUV2BGR_NV12)
        vistas = sin_partes([(QUE[q], seguro, caja, cortada(caja, z, s.ancho, s.alto)) for z in zonas for q, seguro, caja in ronda.detectar(color, s.c, MINIMO, [z]) if q in QUE and (a["otros"] or QUE[q] not in OTROS)], s.seguidor.objetos)
        for o in s.seguidor.pasar(vistas, ahora):
            s.cerrar(o)
        if any(o["registrado"] and not o.get("falsa") and o["que"] not in OTROS and (o["que"] in BUSCA or ahora - o["quieto"] < QUIETO) for o in s.seguidor.objetos):
            s.mov.alguien = True  # un auto estacionado no cuenta
        for o in s.seguidor.objetos:
            if o["visto"] == ahora and (o["que"] not in OTROS or s.llego(o, ahora)):
                s.zonificar(o, ahora)
                s.anotar(o, color, ahora)
        s.activos = [{"id": o["id"], "label": "person-verified" if o["nombre"] else o["que"], "nombre": o["nombre"], "lugar": o.get("entro", ("",))[0], "firme": o["registrado"], "desde": o["desde"], "stationary": ahora - o["quieto"] > QUIETO,
                      "seguridad": round(100 * o["ahora"]), "caja": [o["caja"][0] / s.ancho, o["caja"][1] / s.alto, (o["caja"][2] - o["caja"][0]) / s.ancho, (o["caja"][3] - o["caja"][1]) / s.alto]}
                     for o in s.seguidor.objetos]

    def segunda(s, nv12, ahora):
        """Deja anotado qué conviene mirar mejor, y suma lo que la segunda mirada encontró y el motor no había visto."""
        import cv2
        s.lugares.extend((ahora, (x0 * s.ancho, y0 * s.alto, x1 * s.ancho, y1 * s.alto)) for x0, y0, x1, y1 in s.movidas)
        while s.lugares and (ahora - s.lugares[0][0] > 10 or s.lugares[0][0] < s.giro):  # se sigue mirando un rato: un animal camina y se queda quieto
            s.lugares.popleft()
        while s.miradas and ahora - s.miradas[0][0] > 60:
            s.miradas.popleft()
        medio = lambda k: ((k[0] + k[2]) / 2, (k[1] + k[3]) / 2)
        veces = lambda k: sum(math.dist(m, medio(k)) < .12 * s.alto for _, m in s.miradas)
        ocupado = lambda k: any(o["caja"][0] <= medio(k)[0] <= o["caja"][2] and o["caja"][1] <= medio(k)[1] <= o["caja"][3] for o in s.seguidor.objetos if o["que"] not in OTROS and ahora - o["visto"] < 1)
        caja = next((o["caja"] for o in s.seguidor.objetos if o.get("placa") and ahora - o["visto"] > 1), None)  # lo que recién encontró
        if caja is None or veces(caja) > 12:  # si no, donde menos miró: las ramas se mueven siempre y lo nuevo no puede esperar atrás de ellas
            caja = min((k for _, k in reversed(s.lugares) if not ocupado(k)), key=veces, default=None)
        s.pedido = caja and (ahora, nv12, cuadrado(caja, s.ancho, s.alto, 320, 1.6), medio(caja))
        hallado, s.hallado = s.hallado, None
        if not hallado or hallado[0] < s.giro:  # giró la cámara: ya no está ahí
            return
        _, viejo, vistas = hallado
        for que, seguro, caja in vistas:
            o = min((o for o in s.seguidor.objetos if o["que"] == que and cerca(o["caja"], caja) < 2), key=lambda o: cerca(o["caja"], caja), default=None)
            if o and ahora - o["visto"] < 1.5 and not o.get("placa"):
                continue  # el motor ya lo está viendo
            if o:
                o["puntos"].append(seguro)
                o.update(caja=caja, visto=ahora, quieto=ahora, ahora=seguro)
            else:
                s.seguidor.sumar(que, seguro, caja, ahora)
                o = s.seguidor.objetos[-1]
            o["placa"] = o.get("placa", 0) + 1
            if o["placa"] >= 2:
                o["seguridad"] = max(o["seguridad"], seguro)
            s.zonificar(o, ahora)
            s.anotar(o, cv2.cvtColor(viejo, cv2.COLOR_YUV2BGR_NV12), ahora, hallado[0])

    def anotar(s, o, color, ahora, tomada=None):
        """tomada: de cuándo es la imagen, si no es de ahora."""
        import cv2
        if o.get("cerrado"):
            return
        x0, y0, x1, y1 = o["caja"]
        valor, cambio = o["ahora"] * math.sqrt(max((x1 - x0) * (y1 - y0), 0)), False
        if valor > 1.1 * o["mejor"]:
            x, y, k = cuadrado(o["caja"], s.ancho, s.alto, 300, 1.1)
            o["mejor"], o["tomada"], cambio = valor, tomada or ahora, True
            o["marco"] = [round(min(max(v / t, 0), 1), 4) for v, t in zip(o["caja"], (s.ancho, s.alto) * 2)]  # dónde está en esa foto, de 0 a 1
            o["foto"] = cv2.imencode(".jpg", cv2.resize(color[y:y + k, x:x + k], (175, 175), interpolation=cv2.INTER_AREA))[1].tobytes()  # del mismo tamaño con que se midió la segunda opinión
            o["grande"] = cv2.imencode(".jpg", color, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
        nuevo = not o["registrado"] and (o["seguridad"] >= (CONFIRMA_OTROS if o["que"] in OTROS else CONFIRMA) or o.get("placa", 0) >= 2)
        if nuevo:
            o["registrado"] = True
            s.historial.hacer("INSERT INTO eventos(id, camara, que, desde, visto, seguridad) VALUES(?,?,?,?,?,?)", o["id"], s.nombre, o["que"], o["desde"], ahora, o["seguridad"])
            o["puesto"] = None
            print(time.strftime("%H:%M:%S"), s.nombre, o["que"], round(o["seguridad"], 2), flush=True)
        if o["registrado"]:
            if nuevo or cambio:
                for resto, b in ((".jpg", o["foto"]), ("-grande.jpg", o["grande"])):
                    with open(f"{DATOS}/fotos/{o['id']}{resto}", "wb") as f:
                        f.write(b)
                s.historial.hacer("UPDATE eventos SET caja = ?, foto = ? WHERE id = ?", json.dumps(o["marco"]), o["tomada"], o["id"])
            if (en := (o.get("avisa"), len(o.get("zonas", [])))) != o["puesto"]:
                o["puesto"] = en
                s.historial.hacer("UPDATE eventos SET avisa = ?, zonas = ? WHERE id = ?", en[0], json.dumps(o.get("zonas", []), ensure_ascii=False), o["id"])
            if ahora - o["anotado"] > 5:
                o["anotado"] = ahora
                s.historial.hacer("UPDATE eventos SET visto = ?, seguridad = ?, estuvo = ? WHERE id = ?", ahora, o["seguridad"], json.dumps(o.get("estuvo", {}), ensure_ascii=False), o["id"])
            if o["que"] == "person" and not o["nombre"] and ajustes_vivos["caras"] and o["caras"] < 20 and ahora - o.get("mirada", 0) > 1:
                o["mirada"] = ahora
                o["nombre"] = s.caras.mirar(o, color[max(int(y0), 0):int(y1), max(int(x0), 0):int(x1)], ahora)
                if o["nombre"]:
                    s.historial.hacer("UPDATE eventos SET nombre = ? WHERE id = ?", o["nombre"], o["id"])

    def cerrar(s, o):
        if o["que"] in OTROS and not s.sabido(o):
            s.sabidos.append((o["que"], o["caja"]))
        if o["registrado"] and not o.get("cerrado"):
            o["cerrado"] = True
            s.historial.hacer("UPDATE eventos SET hasta = ?, visto = ?, seguridad = ?, estuvo = ? WHERE id = ?", o["visto"], o["visto"], o["seguridad"], json.dumps(o.get("estuvo", {}), ensure_ascii=False), o["id"])

    def jpg(s, alto=0, marcas=False, calidad=80):
        import cv2, numpy as np
        if s.cuadro is None or time.time() - s.hora > 10:
            return None
        color = cv2.cvtColor(s.cuadro, cv2.COLOR_YUV2BGR_NV12)
        if "ignorado" in (marcas or ()) and (verde := s.mov.ignora()) is not None:
            verde = cv2.resize(verde.astype(np.uint8), (s.ancho, s.alto), interpolation=cv2.INTER_NEAREST)
            color[verde > 0] = (color[verde > 0] * .55 + np.array((0, 200, 0)) * .45).astype(np.uint8)
            cv2.drawContours(color, cv2.findContours(verde, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0], -1, (0, 255, 0), 3)
        for x, y, k in s.zonas if "zonas" in (marcas or ()) else []:
            cv2.rectangle(color, (x, y), (x + k, y + k), (0, 220, 0), 2)
        for x0, y0, x1, y1 in s.movidas if "movimiento" in (marcas or ()) else []:
            cv2.rectangle(color, (int(x0 * s.ancho), int(y0 * s.alto)), (int(x1 * s.ancho), int(y1 * s.alto)), (0, 0, 255), 2)
        if alto and alto != s.alto:
            color = cv2.resize(color, (round(s.ancho * alto / s.alto), alto), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", color, [cv2.IMWRITE_JPEG_QUALITY, calidad])[1].tobytes()


def preguntar(v, mirar=mirada.mirar):
    """Manda a la segunda mirada lo que esa cámara dejó anotado. Devuelve si había algo."""
    import cv2
    pedido, v.pedido = v.pedido, None
    if not pedido:
        return False
    hora, nv12, (x, y, k, *l), medio = pedido
    entera, l = bool(l), l[0] if l else k  # con cuatro números es la imagen entera: ahí solo personas, porque a una chapa quieta en el pasto le dice «gato» con .86
    v.preguntado = hora
    if medio:
        v.miradas.append((hora, medio))
    r = mirar(cv2.imencode(".jpg", cv2.cvtColor(nv12, cv2.COLOR_YUV2BGR_NV12)[y:y + l, x:x + k], [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
    if r and (r := [(que, seguro, (x + a * k, y + b * l, x + c * k, y + d * l)) for que, seguro, (a, b, c, d) in r if seguro >= BUSCA.get(que, 9) and (que == "person" or not entera)]):
        v.hallado, v.hallo = (hora, nv12, ronda.juntar(r)), hora
    return True


def recorrer(vistas, ahora):
    """Le toca a la segunda mirada ver la imagen entera de una cámara, se mueva algo o no: así encuentra también lo que el motor no vio y lo que está donde se ignora el movimiento.
    Devuelve la cámara, o None si todas se miraron hace poco."""
    v = min((v for v in vistas if v.cuadro is not None and ahora - v.hora < 2 and not v.mov.falta), key=lambda v: v.entera, default=None)
    if not v or ahora - v.entera < ENTERA:
        return None
    v.entera = ahora
    v.pedido = v.hora, v.cuadro, (0, 0, v.ancho, v.alto), None
    return v


def turnos():
    """Una imagen por vez entre todas las cámaras: primero donde recién encontró algo, después la que espera hace más."""
    recorrida = None
    while True:
        try:
            recorrida = None if recorrida else recorrer(list(todas.values()), time.time())  # nunca dos seguidas: con muchas cámaras no dejaría lugar para lo que se mueve
            v = recorrida or min((v for v in list(todas.values()) if v.pedido), key=lambda v: (time.time() - v.hallo > 12, v.preguntado), default=None)
            if not v or not preguntar(v) or time.time() - mirada.falla[0] < 20:
                time.sleep(.2)
        except Exception as x:
            print("turnos:", type(x).__name__, x, flush=True)
            time.sleep(5)


class Caras:
    """Personas cargadas en /datos/caras/NOMBRE. Las caras que no reconoce quedan en _sin_nombre."""
    CARPETA, SIN = "/datos/caras", "_sin_nombre"
    ORIGEN = "https://github.com/opencv/opencv_zoo/raw/main/models/"
    MODELOS = {"cara.onnx": ("face_detection_yunet/face_detection_yunet_2023mar.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
               "quien.onnx": ("face_recognition_sface/face_recognition_sface_2021dec.onnx", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79")}
    # Medido el 2026-12-30 con 356 caras de estas cámaras: de 29 parejas de detecciones que estaban a la vez, se confunden 5 con .5 y 2 con .6, y esas 2 parecen ser la misma persona contada dos veces.
    PARECIDO, SEGURO = .5, .6  # para reconocer en vivo, que además pide dos miradas; y para ponerle nombre solo a lo que ya pasó

    def __init__(s):
        s.candado, s.sabe, s.hechas = threading.RLock(), None, {}

    def cargar(s):
        import cv2, hashlib
        from urllib.request import urlopen
        d = "/datos/caras-modelo"
        os.makedirs(d, exist_ok=True)
        for n, (donde, huella) in s.MODELOS.items():
            if not os.path.exists(f"{d}/{n}"):
                with urlopen(s.ORIGEN + donde, timeout=60) as r:
                    b = r.read()
                if hashlib.sha256(b).hexdigest() != huella:
                    raise ValueError(f"{n} no es el archivo esperado")
                with open(f"{d}/{n}.tmp", "wb") as f:
                    f.write(b)
                os.replace(f"{d}/{n}.tmp", f"{d}/{n}")
        s.busca = cv2.FaceDetectorYN.create(d + "/cara.onnx", "", (320, 320), .8)
        s.quien = cv2.FaceRecognizerSF.create(d + "/quien.onnx", "")

    def sacar(s, img, minimo=0):
        """(números que describen la cara más grande de la imagen, su recorte) o None."""
        import cv2
        if img is None or min(img.shape[:2]) < 20:
            return None
        with s.candado:
            if s.sabe is None:
                s.cargar()
                s.sabe = {}
                s.leer()
            k = min(1, 960 / max(img.shape[:2]))
            img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
            s.busca.setInputSize(img.shape[1::-1])
            _, hay = s.busca.detect(img)
            if hay is None:
                return None
            c = max(hay, key=lambda c: c[2] * c[3])
            if c[2] < minimo:
                return None
            recta = s.quien.alignCrop(img, c)
            return s.quien.feature(recta)[0].copy(), recta

    def leer(s):
        """Aprende las fotos cargadas. Las que ya conoce no las vuelve a mirar."""
        import cv2, numpy as np
        nuevo = {}
        for n in [*s.personas(), s.SIN]:
            for a in s.fotos(n):
                ruta = f"{s.CARPETA}/{n}/{a}"
                if ruta not in s.hechas:
                    img = cv2.imread(ruta)
                    if img is None:
                        s.hechas[ruta] = None
                    elif img.shape[:2] == (112, 112):  # ya es una cara recortada y derecha: buscarla de nuevo ahí falla en la mayoría
                        s.hechas[ruta] = s.quien.feature(img)[0].copy(), img
                    else:
                        s.hechas[ruta] = s.sacar(cv2.copyMakeBorder(img, *[max(img.shape) // 4] * 4, cv2.BORDER_REPLICATE))
                if s.hechas[ruta]:
                    v = s.hechas[ruta][0]
                    nuevo.setdefault(n, []).append(v / np.linalg.norm(v))
        s.sin = nuevo.pop(s.SIN, []), [a for a in s.fotos(s.SIN) if s.hechas[f"{s.CARPETA}/{s.SIN}/{a}"]]  # las que no tienen nombre
        s.sabe = nuevo

    def personas(s):
        return sorted(n for n in os.listdir(s.CARPETA) if n != s.SIN and os.path.isdir(f"{s.CARPETA}/{n}")) if os.path.isdir(s.CARPETA) else []

    def fotos(s, n):
        d = f"{s.CARPETA}/{n}"
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def parecido(s, v):
        import numpy as np
        v = v / np.linalg.norm(v)
        return max(((float(max(v @ w for w in ws)), n) for n, ws in s.sabe.items()), default=(0, None))

    def mirar(s, o, recorte, ahora):
        """El nombre, cuando dos miradas distintas coinciden; si no, None."""
        import cv2
        try:
            r = s.sacar(recorte, 24)
        except Exception as x:
            print("caras:", x, flush=True)
            o["caras"] = 99
            return None
        if not r:
            return None
        o["caras"] += 1
        cuanto, n = s.parecido(r[0])
        if cuanto >= s.PARECIDO:
            o["votos"].append(n)
            return n if o["votos"].count(n) >= 2 else None
        if o["caras"] <= 3:
            os.makedirs(f"{s.CARPETA}/{s.SIN}", exist_ok=True)
            cv2.imwrite(f"{s.CARPETA}/{s.SIN}/{ahora:.2f}-{o['id'][-6:]}.jpg", r[1])

    def nombrar(s, n, cual, recorte=None):
        """Las caras de una detección son de n; sin n, vuelven a quedar sin nombre. cual: el final de su id. recorte: la persona en la foto, por si no se guardó ninguna cara.
        Devuelve (cuántas caras tiene de esa detección, el final del id de las otras detecciones que son la misma persona)."""
        import cv2, numpy as np
        with s.candado:
            if s.sabe is None:
                s.cargar()
            def pasar(de, a, sola=False):  # la s marca las que se sumaron solas
                os.makedirs(f"{s.CARPETA}/{n or s.SIN}", exist_ok=True)
                os.replace(f"{s.CARPETA}/{de}/{a}", f"{s.CARPETA}/{n or s.SIN}/{a.replace('s-', '-').replace('-', 's-' if sola else '-')}")
            suyas = [(d, a) for d in [*s.personas(), s.SIN] for a in s.fotos(d) if a.endswith(f"-{cual}.jpg")]
            [pasar(d, a) for d, a in suyas]
            s.sabe = s.sabe or {}
            if n and not suyas and (r := s.sacar(recorte, 24)):
                os.makedirs(f"{s.CARPETA}/{n}", exist_ok=True)
                cv2.imwrite(f"{s.CARPETA}/{n}/{time.time():.2f}-{cual}.jpg", r[1])
                suyas = [r]
            s.leer()
            otras = set()
            if n and suyas:
                firmes = [r[0] / np.linalg.norm(r[0]) for a in s.fotos(n) if "s-" not in a and (r := s.hechas[f"{s.CARPETA}/{n}/{a}"])]  # las que puso una persona: así un error no arrastra a otro
                for v, a in zip(*s.sin):
                    if s.parecido(v)[1] == n and max((float(v @ f) for f in firmes), default=0) >= s.SEGURO:
                        pasar(s.SIN, a, True)
                        otras.add(a[:-4].rpartition("-")[2])
                s.leer()
            for d in s.personas():
                if not s.fotos(d):
                    os.rmdir(f"{s.CARPETA}/{d}")
            return len(suyas), otras

    def agregar(s, n, datos):
        import cv2, numpy as np
        img = cv2.imdecode(np.frombuffer(datos, np.uint8), 1)
        r = s.sacar(img)
        if not r:
            return False
        os.makedirs(f"{s.CARPETA}/{n}", exist_ok=True)
        cv2.imwrite(f"{s.CARPETA}/{n}/{time.time():.3f}.jpg", r[1])
        with s.candado:
            s.leer()
        return True


def grabar(nombre, c, historial, vista):
    """Graba sin tocar la imagen, en tramos cortos. Va aparte de la detección: si aquella se traba, igual se graba."""
    d = f"{GRABACIONES}/{nombre}"
    os.makedirs(d, exist_ok=True)
    while True:
        p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", *c["entrada"].split(), *RELOJ.split(), "-i", f"rtsp://127.0.0.1:8554/{nombre}", "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac", "-ar", "16000",
                              "-f", "segment", "-segment_time", "10", "-segment_format", "mp4", "-reset_timestamps", "1", "-strftime", "1", "-segment_list", "pipe:1", "-segment_list_type", "csv", f"{d}/%Y%m%d-%H%M%S.mp4"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while select.select([p.stdout], [], [], CALLADA)[0] and (linea := p.stdout.readline()):
            try:
                archivo, a, b = linea.strip().split(",")
                desde = time.mktime(time.strptime(archivo[-19:-4], "%Y%m%d-%H%M%S"))
                hasta = desde + float(b) - float(a)
                hubo = [k for t, *k in list(vista.movido) if desde <= t <= hasta]
                celdas, todas_ = [k for k, _ in hubo if k], [k for _, k in hubo]
                historial.hacer("INSERT OR REPLACE INTO tramos(ruta, camara, desde, hasta, movimiento, celdas, todas) VALUES(?,?,?,?,?,?,?)", f"{nombre}/{os.path.basename(archivo)}", nombre, desde, hasta, len(celdas), *(functools.reduce(operator.or_, k, 0).to_bytes(72) for k in (celdas, todas_)))
                vista.grabado = time.time()
            except (ValueError, sqlite3.Error) as x:
                print(time.strftime("%H:%M:%S"), nombre, "tramo:", x, flush=True)
        if p.poll() is None and time.time() - vista.hora < 15:  # hay imagen y no se graba
            print(time.strftime("%H:%M:%S"), nombre, "la grabación se trabó: arranca de nuevo", flush=True)
        p.kill()
        p.wait()
        time.sleep(5)


def oir(nombre, c, historial, vista):
    """Anota en el historial los sonidos que importan. Los de dos lentes tienen un solo micrófono: va con la vista fija."""
    modelo, s = None, oido.Sucesos()

    def anotar(lo_oido, ahora):
        nuevos, fin = s.pasar(lo_oido, ahora)
        for o in nuevos:
            o["id"] = f"{ahora:.3f}-{secrets.token_hex(3)}"
            foto = vista.jpg()
            if foto:
                import cv2, numpy as np
                chica = cv2.imencode(".jpg", cv2.resize(cv2.imdecode(np.frombuffer(foto, np.uint8), 1), (175, 98), interpolation=cv2.INTER_AREA))[1].tobytes()
                for resto, b in ((".jpg", chica), ("-grande.jpg", foto)):
                    with open(f"{DATOS}/fotos/{o['id']}{resto}", "wb") as f:
                        f.write(b)
            historial.hacer("INSERT INTO eventos(id, camara, que, desde, visto, seguridad) VALUES(?,?,?,?,?,?)", o["id"], nombre, o["que"], o["desde"], o["visto"], o["seguridad"])
            print(time.strftime("%H:%M:%S"), nombre, "se oye:", o["que"], round(o["seguridad"], 2), flush=True)
        for o in fin:
            historial.hacer("UPDATE eventos SET hasta = ?, visto = ?, seguridad = ? WHERE id = ?", o["visto"], o["visto"], o["seguridad"], o["id"])

    while True:
        try:
            # solo mientras haya imagen: una conexión puede quedar cruzada, con el video en el canal del sonido, y escucharla la mantendría viva
            sigue = lambda: ajustes_vivos["sonidos"] and time.time() - vista.hora < 15
            if sigue():
                modelo = modelo or oido.Modelo()
                oido.escuchar(modelo, f"rtsp://127.0.0.1:8554/{nombre}", c["entrada"].split(), anotar, sigue)
        except Exception as x:
            print(time.strftime("%H:%M:%S"), nombre, "oído:", type(x).__name__, x, flush=True)
        anotar([], time.time() + max(oido.PAUSA.values()) + 1)  # cierra lo que quedó abierto
        time.sleep(15)


def sobran(tramos, eventos, a, ahora, guardados={}):
    """Rutas de los tramos que ya cumplieron su tiempo. eventos y guardados: {cámara: [(desde, hasta)]}."""
    r = []
    for t in tramos:
        if any(d < t["hasta"] and h > t["desde"] for d, h in guardados.get(t["camara"], [])):
            continue
        dias = (ahora - t["hasta"]) / 86400
        if dias > a["todo"] and (dias > a["movimiento"] or not t["movimiento"]):
            if dias > a["personas"] or not any(d - 10 < t["hasta"] and h + 10 > t["desde"] for d, h in eventos.get(t["camara"], [])):
                r.append(t["ruta"])
    return r


def conserva(historial, camara, desde, hasta, a):
    """Por qué se conserva ese rato, con las mismas reglas que sobran(): cuánto está guardado para siempre, y [motivo, hasta cuándo] de lo demás."""
    tramos = historial.hacer("SELECT desde, hasta, movimiento FROM tramos WHERE camara = ? AND hasta > ? AND desde < ?", camara, desde, hasta)
    eventos = historial.hacer("SELECT que, desde, visto FROM eventos WHERE camara = ? AND descartada = 0 AND visto + 10 > ? AND desde - 10 < ?", camara, min((t["desde"] for t in tramos), default=0), max((t["hasta"] for t in tramos), default=0))
    fijos = historial.hacer("SELECT desde, hasta FROM guardados WHERE camara = ?", camara)
    sueltos = [t for t in tramos if not any(g["desde"] < t["hasta"] and g["hasta"] > t["desde"] for g in fijos)]
    de = lambda t: [e["que"] for e in eventos if e["desde"] - 10 < t["hasta"] and e["visto"] + 10 > t["desde"]]
    motivos = {"todo": sueltos, "movimiento": [t for t in sueltos if t["movimiento"]] if a["movimiento"] > a["todo"] else [], "personas": [t for t in sueltos if de(t)] if a["personas"] > a["todo"] else []}
    return {"dias": a["personas"], "hay": bool(tramos), "guardado": "" if len(sueltos) == len(tramos) else "parte" if sueltos else "todo",
            "que": sorted({q for t in motivos["personas"] for q in de(t)}), "motivos": [[k, max(t["hasta"] for t in ts) + 86400 * a[k]] for k, ts in motivos.items() if ts]}


MAS_VIEJOS = """SELECT ruta FROM tramos t WHERE NOT EXISTS (SELECT 1 FROM guardados g WHERE g.camara = t.camara AND g.desde < t.hasta AND g.hasta > t.desde)
    ORDER BY desde LIMIT 2000"""  # ni quedándose sin espacio se borra lo que alguien guardó


def pasados(historial, camara, tope):
    """Lo más viejo de una cámara que no entra en su tope de bytes. Lo guardado para siempre no se borra ni cuenta."""
    r = []
    for t in historial.hacer("""SELECT ruta FROM tramos t WHERE camara = ? AND NOT EXISTS (SELECT 1 FROM guardados g WHERE g.camara = t.camara AND g.desde < t.hasta AND g.hasta > t.desde)
                                ORDER BY desde DESC""", camara):
        try:
            tope -= os.stat(f"{GRABACIONES}/{t['ruta']}").st_size
        except FileNotFoundError:
            pass
        if tope < 0:
            r.append(t["ruta"])
    return r


def limpiar(historial):
    global ajustes_vivos, pisos_vivos
    vuelta = 0
    while True:
        try:
            ajustes_vivos, pisos_vivos = a, _ = ajustes(), pisos.leer()
            if vuelta % 60 == 0:
                ahora, eventos, guardados = time.time(), {}, {}
                for g in historial.hacer("SELECT camara, desde, hasta FROM guardados"):
                    guardados.setdefault(g["camara"], []).append((g["desde"], g["hasta"]))
                for e in historial.hacer("SELECT camara, desde, visto FROM eventos WHERE descartada = 0"):
                    eventos.setdefault(e["camara"], []).append((e["desde"], e["visto"]))
                rutas = sobran(historial.hacer("SELECT * FROM tramos WHERE hasta < ?", ahora - 86400 * min(a["todo"], a["movimiento"])), eventos, a, ahora, guardados)
                if shutil.disk_usage(GRABACIONES).free < LIBRE:
                    print("Queda poco espacio en el disco: borro lo más viejo.", flush=True)
                    rutas += [t["ruta"] for t in historial.hacer(MAS_VIEJOS)]
                for n, c in ronda.CAMARAS.items():
                    if c["tope_gb"]:  # un poco menos, por lo que se graba hasta la próxima limpieza
                        rutas += [r for v in (n, n + "_fija") for r in pasados(historial, v, c["tope_gb"] * .98e9)]
                for r in rutas:
                    borrar(f"{GRABACIONES}/{r}")
                    historial.hacer("DELETE FROM tramos WHERE ruta = ?", r)
                for e in historial.hacer("SELECT id FROM eventos WHERE visto < ? AND id NOT IN (SELECT evento FROM guardados WHERE evento IS NOT NULL)", ahora - 86400 * a["personas"]):
                    borrar(f"{DATOS}/fotos/{e['id']}.jpg", f"{DATOS}/fotos/{e['id']}-grande.jpg")
                    historial.hacer("DELETE FROM eventos WHERE id = ?", e["id"])
                for d, dura in ((DATOS + "/clips", 3600), (f"{Caras.CARPETA}/{Caras.SIN}", 30 * 86400)):
                    for n in os.listdir(d) if os.path.isdir(d) else []:
                        if ahora - os.stat(f"{d}/{n}").st_mtime > dura:
                            borrar(f"{d}/{n}")
        except Exception as x:
            print("limpieza:", type(x).__name__, x, flush=True)
        vuelta += 1
        time.sleep(10)


def borrar(*rutas):
    for r in rutas:
        try:
            os.remove(r)
        except FileNotFoundError:
            pass


armando, acelerando = threading.Semaphore(2), threading.Semaphore(1)  # aparte: acelerar tarda, y no tiene que frenar a los demás videos


def acelerar(tramos):
    """(lista para ffmpeg, opciones): la primera imagen de cada tramo, a 12 por segundo. En ratos largos saltea tramos, para que siempre tarde parecido."""
    # shortcut: una imagen cada 10 s o más, lo que pasa rápido puede no salir; descomprimir todo si hace falta verlo
    return "".join(f"file '{GRABACIONES}/{t['ruta']}'\noutpoint 0.05\n" for t in tramos[::-(-len(tramos) // 1440)]), \
        ["-an", "-vf", "setpts=N/12/TB,scale=-2:720,format=nv12,hwupload", "-r", "12", "-c:v", "h264_vaapi", "-rc_mode", "VBR", "-b:v", "4M", "-g", "24"]


def clip(historial, camara, desde, hasta, rapido=False):
    """Une los tramos de ese rato en un video. Devuelve el nombre del archivo, o None si no hay nada grabado."""
    tramos = historial.hacer("SELECT ruta, desde FROM tramos WHERE camara = ? AND hasta > ? AND desde < ? ORDER BY desde", camara, desde, hasta)
    tramos = [t for t in tramos if os.path.exists(f"{GRABACIONES}/{t['ruta']}")]
    if not tramos:
        return None
    nombre = f"{camara}-{tramos[0]['desde']:.0f}-{tramos[-1]['desde']:.0f}{'-acelerado' * rapido}.mp4"
    lista, como = acelerar(tramos) if rapido else ("".join(f"file '{GRABACIONES}/{t['ruta']}'\n" for t in tramos), ["-c", "copy"])
    ruta = f"{DATOS}/clips/{nombre}"
    with acelerando if rapido else armando:
        if os.path.exists(ruta):
            os.utime(ruta)
            return nombre
        propio = f"{ruta}.{secrets.token_hex(4)}"
        with open(propio + ".txt", "w") as f:
            f.write(lista)
        try:
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *(["-threads", "2", "-vaapi_device", "/dev/dri/renderD128", "-skip_frame", "nokey"] if rapido else []), "-f", "concat", "-safe", "0", "-i", propio + ".txt", *como, "-movflags", "+faststart", "-f", "mp4", propio], check=True, timeout=120)
            os.replace(propio, ruta)
        finally:
            borrar(propio + ".txt", propio)
    return nombre


def rangos(tramos, hueco=30):
    """Une los tramos seguidos: [[desde, hasta]]."""
    r = []
    for t in tramos:
        if r and t["desde"] - r[-1][1] < hueco:
            r[-1][1] = max(r[-1][1], t["hasta"])
        else:
            r.append([t["desde"], t["hasta"]])
    return r


class Mando:
    """Mueve las cámaras a mano. Si no se renueva la orden, frena sola: que se corte la red no la deja girando."""
    DURA = 1

    def __init__(s):
        s.hasta, s.candado = {}, threading.Lock()
        threading.Thread(target=s.frenar, daemon=True).start()

    def mover(s, n, x, y):
        with s.candado:
            va, s.hasta[n] = s.hasta.get(n), (time.time() + s.DURA, x, y)
        if not va or va[1:] != (x, y):
            ronda.orden(ronda.CAMARAS[n], "ContinuousMove", f'<Velocity><PanTilt xmlns="http://www.onvif.org/ver10/schema" x="{x}" y="{y}"/></Velocity>', aparte=False)

    def parar(s, n):
        with s.candado:
            s.hasta.pop(n, None)
        ronda.orden(ronda.CAMARAS[n], "Stop", "<PanTilt>true</PanTilt><Zoom>true</Zoom>", aparte=False)

    def frenar(s):
        while True:
            for n, (h, *_) in list(s.hasta.items()):
                if time.time() > h:
                    try:
                        s.parar(n)
                    except Exception as x:
                        print("frenar:", n, x, flush=True)
                        s.hasta[n] = (time.time() + .5, None, None)  # no se rinde
            time.sleep(.1)


def pedir_go2rtc(metodo, **q):
    with urlopen(Request("http://127.0.0.1:1984/api/streams?" + urlencode(q), method=metodo), timeout=8) as r:
        return json.load(r)


def hablar(n, codec, cuerpo, pedir=pedir_go2rtc, margen=5):
    """Pasa un mensaje por el parlante y espera a que termine. Todo junto tarda menos que los 60 segundos que espera la web.
    El audio viene de afuera: ffmpeg lo abre solo como lo que graban los navegadores, sin red. Está en memoria, nunca en el disco, y se borra siempre."""
    no = lambda codigo, texto: ({"message": texto}, codigo)
    formato = "matroska" if cuerpo[:4] == b"\x1aE\xdf\xa3" else "ogg" if cuerpo[:4] == b"OggS" else "mov" if cuerpo[4:8] == b"ftyp" else ""
    if len(cuerpo) > HABLA_PESO:
        return no(413, "El mensaje es demasiado largo.")
    if not formato:
        return no(400, "No se entendió la grabación. Probá de nuevo.")
    candado = hablando.setdefault(n, threading.Lock())
    if not candado.acquire(blocking=False):
        return no(409, "Hay otra persona hablando por esta cámara. Probá de nuevo en un momento.")
    try:
        with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
            with open(d + "/llego", "wb") as f:
                f.write(cuerpo)
            try:
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-codec_whitelist", "opus,libopus,aac", "-f", formato, "-t", str(HABLA), "-i", f"file:{d}/llego",
                                "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", "-f", "wav", d + "/voz.wav"], timeout=5, check=True, capture_output=True)
                with wave.open(d + "/voz.wav") as w:
                    dura = w.getnframes() / w.getframerate()
            except (subprocess.SubprocessError, wave.Error, EOFError):
                dura = 0
            if not dura:
                return no(400, "No se entendió la grabación. Probá de nuevo.")
            try:
                pedir("POST", dst=n + "_habla", src=f"ffmpeg:{d}/voz.wav#audio={codec}#input=file")  # contesta cuando la cámara aceptó
                desde = time.time()
                while (sigue := pedir("GET", src=n + "_habla")["consumers"]) and time.time() < desde + dura + margen:
                    time.sleep(.3)
                if sigue or time.time() < desde + dura - 1:
                    return no(502, "La cámara cortó antes de terminar. Puede ser que haya sonado solo una parte.")
            except OSError as x:
                print("hablar:", n, type(x).__name__, x, flush=True)
                return no(502, "La cámara no aceptó el mensaje: no salió nada. Probá de nuevo en un rato." if isinstance(x, HTTPError) else "La cámara no contestó. No se sabe si el mensaje salió.")
            finally:
                with contextlib.suppress(OSError):
                    pedir("POST", dst=n + "_habla", src="")  # corta lo que quede sonando
    finally:
        candado.release()
    return {}


class Pedidos(BaseHTTPRequestHandler):
    protocol_version, timeout = "HTTP/1.1", 60

    def mandar(s, b, codigo=200, tipo="application/json"):
        b = b if isinstance(b, bytes) else json.dumps(b).encode()
        s.send_response(codigo)
        s.send_header("Content-Type", tipo)
        s.send_header("Content-Length", str(len(b)))
        s.end_headers()
        s.wfile.write(b)

    def do_GET(s):
        s.atender()

    def do_POST(s):
        s.atender()

    def atender(s):
        try:
            u = urlsplit(s.path)
            largo = int(s.headers.get("Content-Length") or 0)
            r = responder(s.command, unquote(u.path).removeprefix("/api/").split("/"), {k: v[0] for k, v in parse_qs(u.query).items()}, s.rfile.read(largo) if largo else b"")
            s.mandar(*r) if isinstance(r, tuple) else s.mandar(r)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, KeyError, IndexError) as x:
            s.mandar({"message": f"pedido mal hecho: {x}"}, 400)
        except Exception as x:
            print("pedido:", type(x).__name__, x, flush=True)
            s.mandar({"message": "no se pudo"}, 503)

    def log_message(s, *a):
        pass


class Servidor(ThreadingHTTPServer):
    def service_actions(s):
        """Se llama sola dos veces por segundo. Si deja de pasar un minuto, el motor quedó trabado: escribe en qué estaba cada hilo y sale, y Docker lo prende de nuevo."""
        faulthandler.dump_traceback_later(60, exit=True)


def responder(metodo, partes, q, cuerpo):
    no = ({"message": "no existe"}, 404)
    match metodo, partes:
        case "GET", ["events"]:
            return historial.eventos(q)
        case "GET", ["events", i, "thumbnail.jpg" | "snapshot.jpg" as cual]:
            for v in todas.values():
                for o in list(v.seguidor.objetos):  # lo que todavía no se registró está solo en memoria
                    if o["id"] == i and o["foto"]:
                        return o["foto" if cual[0] == "t" else "grande"], 200, "image/jpeg"
            if not re.fullmatch(r"[\d.]+-[0-9a-f]+", i):
                return no
            try:
                with open(f"{DATOS}/fotos/{i}{'' if cual[0] == 't' else '-grande'}.jpg", "rb") as f:
                    return f.read(), 200, "image/jpeg"
            except FileNotFoundError:
                return no
        case "POST", ["events", i, "description"]:
            d = json.loads(cuerpo)
            if d.get("que", "person") not in QUE.values():
                raise ValueError("no existe ese tipo")
            # solo: lo pide el sistema por su cuenta, y no puede pisar lo que contestó una persona
            hecho = historial.hacer("UPDATE eventos SET nota = ?, descartada = ? WHERE id = ? AND (NOT ? OR nota IS NULL OR nota NOT LIKE 'Marcada a mano%') RETURNING id", d["description"] and str(d["description"]), int(bool(d.get("descartada"))), i, bool(d.get("solo")))
            for o in [o for v in todas.values() for o in list(v.seguidor.objetos) if hecho and o["id"] == i]:
                o["falsa"] = bool(d.get("descartada"))  # una falsa que sigue ahí no frena que se aprenda qué se mueve siempre
            if hecho and "que" in d:
                historial.hacer("UPDATE eventos SET era = coalesce(era, que), que = ?1, nombre = CASE WHEN que = ?1 THEN nombre END WHERE id = ?2", d["que"], i)
            return {}
        case "POST", ["events", i, "nombre"]:  # de una cosa; el de una persona lo pone solo su cara
            d = json.loads(cuerpo)
            historial.hacer("UPDATE eventos SET nombre = ? WHERE id = ? AND que != 'person' AND (NOT ? OR nota IS NULL OR nota NOT LIKE 'Marcada a mano%')", str(d["nombre"])[:40] or None, i, bool(d.get("solo")))
            return {}
        case "POST", ["events", i, "quien"] if (e := next((e for e in historial.eventos({"id": i}) if e["label"] == "person"), None)):
            import cv2
            n = str(json.loads(cuerpo)["nombre"])
            if n and (not re.fullmatch(r"[^\W_][\w-]{0,39}", n) or n.lower() == "train"):
                raise ValueError("ese nombre no sirve")
            foto = cv2.imread(f"{DATOS}/fotos/{e['id']}-grande.jpg") if e["caja"] else None
            if foto is not None:
                (alto, ancho), (x0, y0, x1, y1) = foto.shape[:2], e["caja"]
                foto = foto[int(y0 * alto):math.ceil(y1 * alto), int(x0 * ancho):math.ceil(x1 * ancho)]
            cuantas, otras = quien_es(n, i[-6:], foto)
            return {"caras": cuantas, "otras": otras}
        case "POST", ["nombres"]:  # cambiar un nombre en todo el historial, o borrarlo si el nuevo está vacío
            d = json.loads(cuerpo)
            historial.hacer("UPDATE eventos SET nombre = ? WHERE nombre = ? AND que != 'person'", str(d["a"])[:40] or None, str(d["de"]))
            return {}
        case "POST", ["vistos"]:
            d = json.loads(cuerpo)
            historial.hacer("UPDATE eventos SET revisado = 1 WHERE revisado = 0 AND (id = ? OR desde <= ?)", str(d.get("id", "")), float(d.get("hasta", 0)))
            return {}
        case "GET", ["filtros"]:
            una = lambda orden: [f[0] for f in historial.hacer(orden)]
            return {"tipos": una("SELECT DISTINCT que FROM eventos"), "nombres": una("SELECT DISTINCT nombre FROM eventos WHERE nombre != '' ORDER BY 1"), "zonas": una("SELECT DISTINCT value FROM eventos, json_each(eventos.zonas) ORDER BY 1"),
                    "sinver": historial.hacer(f"SELECT count(*) FROM eventos WHERE revisado = 0 AND descartada = 0 AND que IN ({','.join('?' * len(oido.ALERTAS))})", *oido.ALERTAS)[0][0]}
        case "GET", ["guardados"]:
            return [dict(g) for g in historial.hacer("SELECT * FROM guardados ORDER BY desde DESC")]
        case "POST", ["guardados"]:
            d = json.loads(cuerpo)
            desde, hasta = float(d["desde"]), float(d["hasta"])
            if d["camara"] not in todas or not 0 < hasta - desde <= 1800:
                raise ValueError("eso no se puede guardar")
            nuevo = historial.hacer("INSERT OR IGNORE INTO guardados(camara, desde, hasta, nombre, evento) VALUES(?,?,?,?,?) RETURNING id", d["camara"], desde, hasta, str(d.get("nombre") or "")[:60], d.get("evento"))
            return {"id": (nuevo or historial.hacer("SELECT id FROM guardados WHERE evento = ?", d.get("evento")))[0]["id"]}
        case "POST", ["guardados", i, "quitar"]:
            historial.hacer("DELETE FROM guardados WHERE id = ?", int(i))
            return {}
        case metodo, ["casos", *resto]:
            r = pedido_casos(metodo, resto, q, cuerpo)
            return no if r is None else r
        case "GET", ["actividad"]:
            return {n: v.activos for n, v in todas.items()}
        case "GET", ["donde", n] if n in todas:  # para marcar una zona donde está parada una persona
            return [p for o in list(todas[n].seguidor.objetos) if o["que"] == "person" and time.time() - o["visto"] < 2 and (p := todas[n].lugar(o["caja"]))]
        case "GET", ["estado"]:
            d = shutil.disk_usage(GRABACIONES)
            prendidos = camaras.leer(camaras.DATOS + "/telefonos.json")
            return {"libre": d.free, "total": d.total, "camaras": {n: {"titulo": v.titulo, "apagada": v.c["telefono"] and not prendidos.get(n), "bien": time.time() - v.hora < 15, "graba": time.time() - v.grabado < 2 * CALLADA, "hora": v.hora, "vivo": n if v.c["dos_lentes"] else n + "_vivo", "mueve": bool(v.c["ruta"]) and n in ronda.CAMARAS, "habla": bool(v.c["habla"]), "lento": round(v.lento, 3)} for n, v in todas.items()}}
        case "GET", ["tramos", n]:
            return rangos(historial.hacer("SELECT desde, hasta FROM tramos WHERE camara = ? AND hasta > ? AND desde < ? ORDER BY desde", n, float(q["desde"]), float(q["hasta"])))
        case "GET", ["conserva", n]:
            return conserva(historial, n, float(q["desde"]), float(q["hasta"]), ajustes_vivos)
        case "GET", ["linea", n]:
            return linea(historial, n, float(q["desde"]), float(q["hasta"]))
        case "GET", ["estadisticas"]:
            return estadisticas(historial, q.get("camara", ""), int(q.get("dias", 7)), time.time(), ajustes_vivos, todas)
        case "GET", ["cambio", n] if n in todas:
            import cv2
            area = [min(max(float(q[k]), 0), 1) for k in ("izquierda", "derecha", "arriba", "abajo")]
            antes, despues = (cuadros(historial, n, t, area) for t in (float(q["desde"]) - 6, float(q["hasta"]) + 6))
            if not antes or not despues:
                return no
            return {"cambio": round(cuanto_cambio(antes, despues), 3), "fotos": [base64.b64encode(cv2.imencode(".jpg", f[-1])[1]).decode() for f in (antes, despues)]}
        case "GET", ["ignorado", n] if n in todas:  # en qué parte de la imagen, y de cada noveno, el movimiento no llama la atención
            m = todas[n].mov.ignora()
            return None if m is None else {"total": float(m.mean()), "partes": [[float(p.mean()) for p in (f[:, :11], f[:, 11:21], f[:, 21:])] for f in (m[:6], m[6:12], m[12:])]}
        case "GET", ["movimiento", n]:
            m = mascara(*(min(max(float(q[k]), 0), 1) for k in ("izquierda", "derecha", "arriba", "abajo")))
            cual = "todas" if q.get("todo") == "1" else "celdas"
            filas = historial.hacer(f"SELECT desde, hasta, {cual} AS celdas FROM tramos WHERE camara = ? AND hasta > ? AND desde < ? AND {cual} IS NOT NULL ORDER BY desde", n, float(q["desde"]), float(q["hasta"]))
            return {"mirado": len(filas), "ratos": rangos([f for f in filas if int.from_bytes(f["celdas"]) & m])}
        case "GET", ["clip", n] if n in todas:
            desde, hasta = float(q["desde"]), float(q["hasta"])
            rapido = q.get("rapido") == "1"
            if not 0 < hasta - desde <= (43200 if rapido else 1800):
                raise ValueError("rato muy largo")
            r = clip(historial, n, desde, hasta, rapido)
            return {"archivo": r} if r else no
        case "POST", ["mover", n] if n in ronda.CAMARAS:
            x, y = (max(min(float(q.get(k, 0)), 1), -1) for k in "xy")
            mando.mover(n, x, y) if x or y else mando.parar(n)
            return {}
        case "POST", ["hablar", n] if n in todas and todas[n].c["habla"]:
            return hablar(n.removesuffix("_fija"), todas[n].c["habla"][0], cuerpo)  # las dos vistas son la misma cámara, con un solo parlante
        case "GET", ["faces"]:
            return {**{n: caras.fotos(n) for n in caras.personas()}, "train": caras.fotos(caras.SIN)}
        case metodo, ["faces", n, *resto] if re.fullmatch(r"[\w-]{1,40}", n) and (n[0] != "_" or n == caras.SIN):
            return pedido_caras(metodo, n, resto, cuerpo) or no
        case "GET", [n, "latest.jpg"] if n in todas:
            b = todas[n].jpg(min(int(q.get("h") or 0), 1080), [k for k, v in (("zonas", "regions"), ("movimiento", "motion"), ("ignorado", "ignorado")) if q.get(v) == "1"])
            return (b, 200, "image/jpeg") if b else ({"message": "sin imagen"}, 503)
    return no


def pedido_casos(metodo, resto, q, cuerpo):
    """Un caso junta cosas guardadas para siempre. Sacarlas, o borrar el caso, no toca lo guardado."""
    d = json.loads(cuerpo) if metodo == "POST" else {}
    nombre, notas = " ".join(str(d.get("nombre") or "").split())[:60], str(d.get("notas") or "").strip()[:2000]
    if len(resto) < 2 and metodo == "POST" and not nombre:
        raise ValueError("falta el nombre")
    match metodo, resto:
        case "GET", []:
            return [dict(c) for c in historial.hacer("SELECT c.*, count(g.id) AS cuantos, min(g.desde) AS desde, max(g.hasta) AS hasta FROM casos c LEFT JOIN guardados g ON g.caso = c.id GROUP BY c.id ORDER BY c.id DESC")]
        case "GET", [i]:
            c, suyos = historial.hacer("SELECT * FROM casos WHERE id = ?", int(i)), [dict(g) for g in historial.hacer("SELECT * FROM guardados WHERE caso = ? ORDER BY desde, id", int(i))]
            return None if not c else {**dict(c[0]), "guardados": suyos, **({"peso": sum(peso(historial, g) for g in suyos)} if "peso" in q else {})}
        case "POST", []:
            return {"id": historial.hacer("INSERT INTO casos(nombre, notas, creado) VALUES(?,?,?) RETURNING id", nombre, notas, time.time())[0]["id"]}
        case "POST", [i]:
            hecho = historial.hacer("UPDATE casos SET nombre = ?, notas = ? WHERE id = ? RETURNING id", nombre, notas, int(i))
        case "POST", [i, "borrar"]:
            hecho = historial.hacer("DELETE FROM casos WHERE id = ? RETURNING id", int(i))
            historial.hacer("UPDATE guardados SET caso = NULL WHERE caso = ?", int(i))
        case "POST", [i, "agregar"]:
            hecho = historial.hacer("UPDATE guardados SET caso = ?1 WHERE id = ?2 AND EXISTS (SELECT 1 FROM casos WHERE id = ?1) RETURNING id", int(i), int(d["guardado"]))
        case "POST", [i, "sacar"]:
            hecho = historial.hacer("UPDATE guardados SET caso = NULL WHERE caso = ? AND id = ? RETURNING id", int(i), int(d["guardado"]))
        case _:
            return None
    return {"id": int(i)} if hecho else None


def peso(historial, g):
    """Cuántos bytes ocupa el video de algo guardado."""
    r = 0
    for t in historial.hacer("SELECT ruta FROM tramos WHERE camara = ? AND hasta > ? AND desde < ?", g["camara"], g["desde"], g["hasta"]):
        try:
            r += os.stat(f"{GRABACIONES}/{t['ruta']}").st_size
        except FileNotFoundError:
            pass
    return r


def quien_es(n, cual, recorte=None):
    """Le pone nombre a la persona de una detección y a las otras detecciones donde la cara es la misma. Devuelve (caras que se le vieron, cuántas otras)."""
    cuantas, otras = caras.nombrar(n, cual, recorte)
    historial.hacer("UPDATE eventos SET nombre = ? WHERE que = 'person' AND substr(id, -6) = ?", n or None, cual)
    for v in todas.values():
        for o in list(v.seguidor.objetos):
            if o["que"] == "person" and o["id"][-6:] == cual:
                o["nombre"] = n or None
    hechas = historial.hacer("UPDATE eventos SET nombre = ? WHERE que = 'person' AND nombre IS NULL AND substr(id, -6) IN (SELECT value FROM json_each(?)) RETURNING id", n, json.dumps(sorted(otras - {cual})))
    return cuantas, len(hechas)


def pedido_caras(metodo, n, resto, cuerpo):
    propia = lambda a: a in caras.fotos(n)
    match metodo, resto:
        case "POST", ["register"] if n != caras.SIN:
            return {"success": True} if caras.agregar(n, cuerpo) else ({"message": "No se ve una cara de frente"}, 400)
        case "GET", ["foto", a] if propia(a):
            with open(f"{caras.CARPETA}/{n}/{a}", "rb") as f:
                return f.read(), 200, "image/jpeg"
        case "POST", ["delete"]:
            borrar(*(f"{caras.CARPETA}/{n}/{a}" for a in json.loads(cuerpo)["ids"] if propia(a)))
            if n != caras.SIN and not caras.fotos(n) and os.path.isdir(f"{caras.CARPETA}/{n}"):
                os.rmdir(f"{caras.CARPETA}/{n}")
        case "POST", ["es", a] if n != caras.SIN and a in caras.fotos(caras.SIN):  # una cara sin nombre es de esta persona
            return {"otras": quien_es(n, a[:-4].rpartition("-")[2])[1]}
        case _:
            return None
    with caras.candado:
        if caras.sabe is not None:
            caras.leer()
    return {"success": True}


def atascadas(todas, ahora, responde):
    """Cámaras que contestan en la red pero hace rato no dan imagen."""
    return [n for n, v in todas.items() if ahora - max(v.hora, arranque[0]) > 120 and responde(v.c)]


def responde(c):
    if c["telefono"]:  # se conecta él: no hay a quién preguntarle
        return False
    try:
        puerto = re.search(r"\{host\}:(\d+)", c["video"])
        socket.create_connection((os.environ[c["host"]], int(puerto[1]) if puerto else 554), 3).close()
        return True
    except OSError:
        return False


def cuidar_go2rtc():
    ruta = "/tmp/go2rtc.json"  # también entiende JSON
    while True:
        with open(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(para_go2rtc(ronda.CAMARAS), f)
        p = subprocess.Popen(["go2rtc", "-config", ruta])
        arranque[0] = time.time()
        while p.poll() is None:
            time.sleep(10)
            mal = atascadas(todas, time.time(), responde)
            if mal:
                print(time.strftime("%H:%M:%S"), "sin imagen aunque la cámara contesta:", *mal, "- reconecto", flush=True)
                p.terminate()
                p.wait()
        print(time.strftime("%H:%M:%S"), "go2rtc arranca de nuevo", flush=True)
        time.sleep(3)


def probar():
    import tempfile
    import numpy as np
    s, c = Seguidor(), (100, 100, 150, 220)
    for k in range(4):
        assert not s.pasar([("person", .8, (100 + 20 * k, 100, 150 + 20 * k, 220)), ("car", .9, (600, 100, 800, 200))], k * .2)
    assert len(s.objetos) == 2 and s.objetos[0]["seguridad"] >= CONFIRMA and s.objetos[0]["quieto"] > 0 and s.objetos[1]["quieto"] == 0
    a = s.objetos[0]["id"]
    s.pasar([("person", .3, (900, 100, 950, 220))], 1)  # otra persona, lejos
    s.pasar([("person", .3, (900, 100, 950, 220))], 5)
    assert len(s.objetos) == 3 and [o["id"] for o in s.pasar([("person", .3, (900, 100, 950, 220))], 8.8)][0] == a and len(s.objetos) == 1 and s.objetos[0]["seguridad"] < CONFIRMA
    m, azar = Movimiento(), np.random.default_rng(1)
    quieta = azar.integers(0, 255, (180, 320), np.uint8)
    assert m.pasar(quieta, 30) == ([], True) and m.pasar(quieta, 30) == ([], False)
    mancha = quieta.copy()
    mancha[50:90, 100:130] = 255
    cajas, gira = m.pasar(mancha, 30)
    assert cajas and not gira and cajas[0][0] < 115 / 320 < cajas[0][2], cajas
    azul = np.full((90, 160, 3), 90, np.uint8)
    otra = azul + 30
    assert cuanto_cambio([azul], [otra]) == 0  # cambió la luz, no las cosas
    otra[30:60, 50:90] = 250
    assert .05 < cuanto_cambio([azul, azul], [otra, otra]) < .2 and cuanto_cambio([azul], [otra, azul]) == 0  # una hoja que pasa no cuenta
    assert m.celdas & m.todas == m.celdas and m.celdas & mascara(100 / 320, 130 / 320, 50 / 180, 90 / 180) and not m.celdas & mascara(.6, 1, 0, 1) and mascara(0, 1, 0, 1).bit_count() == 576 and mascara(0, .01, 0, .01) == 1 << 575
    assert m.pasar(np.full((180, 320), 255, np.uint8), 30) == ([], True)  # giró: no es movimiento
    import cv2
    todo = cv2.normalize(cv2.GaussianBlur(np.random.default_rng(2).integers(0, 256, (180, 900), np.uint8), (0, 0), 4), None, 0, 255, cv2.NORM_MINMAX)
    gira, mira = Movimiento(True), lambda x: todo[:, x:x + 320].copy()
    assert all(gira.pasar(mira(2 * k), 30) == ([], True) for k in range(30))  # gira despacio
    for k in range(300):  # quieta, con una rama que se mueve siempre
        c = mira(60)
        c[20:60, 20:60] = 255 * (k % 2)
        gira.pasar(c, 30)
    habitual = gira.habitual.max()
    for x in (*range(60, 400, 40), *range(400, 60, -40), *[60] * 12):
        gira.pasar(mira(x), 30)
    assert habitual > .8 and gira.habitual.max() > .7 and len(gira.vistas) == 1, (habitual, gira.habitual.max(), len(gira.vistas))  # volvió: se acuerda de la rama
    m, base, k = Movimiento(), np.zeros((180, 320), np.uint8), 0

    def hojas(gato=False):
        nonlocal k
        k, img = k + 1, base.copy()
        img[20:80, 20:100] = 255 * (k // 2 % 2)
        img[120:150, 200:240] = 255 * gato
        return m.pasar(img, 30)[0]

    assert any([hojas() for _ in range(4)])  # al principio la rama llama la atención
    [hojas() for _ in range(40 * CADA)]
    assert not any([hojas() for _ in range(4)]) and any([hojas() == [] and m.todas for _ in range(4)]) and [len(hojas(True)), hojas(True)[0][0] > .5] == [1, True]  # ya no, pero lo que aparece en otro lado sí
    for _ in range(12 * 60 * CADA):
        m.pasar(base, 30)
    assert any([hojas() for _ in range(4)])  # se quedó quieta un buen rato: vuelve a llamar la atención
    with tempfile.TemporaryDirectory() as tmp:
        for alguien in (True, False):
            m = Movimiento(False, tmp + "/h.npz")
            for _ in range(605 * CADA):  # diez minutos de viento
                m.alguien = alguien
                hojas()
            m = Movimiento(False, tmp + "/h.npz")  # se reinició
            m.pasar(base, 30)
            assert m.ignora().any() != alguien and m.ignora().mean() < .3
            assert any([hojas() for _ in range(4)]) == alguien and max(len(hojas(True)) for _ in range(4)) == 1 + alguien, alguien  # se acuerda, salvo que ahí hubiera alguien
        [hojas() for _ in range(20 * CADA)]  # que se asiente lo último que apareció
        assert not any([hojas() for _ in range(4)])
        m.atenta = True
        assert any([hojas() for _ in range(4)]) and not m.ignora().any()  # apagado: atiende todo
        m.atenta = False
        assert not any([hojas() for _ in range(4)])  # y no perdió lo aprendido
        m.vista[3] -= m.DURA
        m.habitual[:] = 0
        assert any([hojas() for _ in range(4)])  # un día sin moverse: se olvidó
        w = Vista("w", "x", {"ancho": 640, "alto": 360, "ruta": ""}, None, None)
        w.cuadro, w.hora, w.mov = np.full((540, 640), 128, np.uint8), time.time(), Movimiento()
        assert w.mov.ignora() is None and w.jpg(marcas=["ignorado"])  # recién prendida: no hay nada que pintar
        w.mov.habitual = np.zeros((18, 32), np.float32)
        w.mov.habitual[:6, :11] = .6
        verde = cv2.imdecode(np.frombuffer(w.jpg(marcas=["ignorado"]), np.uint8), 1).astype(int)
        assert verde[60, 100, 1] > verde[60, 100, 2] + 40 and abs(verde[300, 500, 1] - verde[300, 500, 2]) < 8
        todas["w"] = w
        r = responder("GET", ["ignorado", "w"], {}, b"")
        assert r["partes"] == [[1, 0, 0], [0, 0, 0], [0, 0, 0]] and round(r["total"], 3) == .115, r
        del todas["w"]
        gira = Movimiento(True, tmp + "/g.npz")
        for k in range(610 * CADA):
            c = mira(60)
            c[20:60, 20:60] = 255 * (k // 2 % 2)
            gira.pasar(c, 30)
        gira = Movimiento(True, tmp + "/g.npz")
        [gira.pasar(mira(60), 30) for _ in range(20)]
        assert len(gira.vistas) == 1 and (time.time() - gira.vista[3] < 60).any()
        [gira.pasar(mira(400), 30) for _ in range(40)]
        assert len(gira.vistas) == 2 and not gira.vista[3].any()  # en otro lugar no vale lo de ahí
        open(tmp + "/h.npz", "w").write("roto")
        assert not Movimiento(False, tmp + "/h.npz").vista[3].any()
    assert cuadrado((0, 0, 50, 50), 1280, 720, 320, 1.6) == (0, 0, 320) and cuadrado((1200, 600, 1280, 720), 1280, 720, 320, 1.6) == (960, 400, 320)
    assert cuadrado((0, 0, 1280, 720), 1280, 720, 320, 1.6)[2] == 720
    v, leer = Vista("fija", "x", {"ancho": 100, "alto": 100, "ruta": "", "dos_lentes": False}, None, None), ronda.leer_json
    fila = "A" * 64 + "B" * 48 + "." * 48  # a la izquierda restringido, al medio público, a la derecha sin pintar
    pisos_vivos.update(lugares=pisos.INICIALES, pintado={"fija": fila * pisos.ALTO})
    pisa = lambda o, x, veces: [o.update(caja=(x, 0, x + 10, 50)) or v.zonificar(o, next(reloj)) or (o["avisa"], len(o.get("zonas", []))) for _ in range(veces)]
    reloj, uno = iter(range(1000)), lambda que="person": {"que": que, "quieto": 0}
    assert v.lugar((60, 0, 80, 50)) == (.7, .5)
    o = uno()
    assert pisa(o, 80, 3) == [(-1, 0), (-1, 0), (1, 0)]  # sin pintar: valen los avisos de siempre
    o = uno()
    assert pisa(o, 50, 3)[-1] == (-1, 1) and pisa(o, 10, 2)[-1] == (-1, 1) and pisa(o, 50, 1) and pisa(o, 10, 3)[-1] == (-1, 2) and o["zonas"] == ["Lugar público", "Lugar restringido"], o  # en orden, y pisar el límite un instante no cuenta
    o = uno()
    pisa(o, 50, 13), pisa(o, 10, 1), pisa(o, 50, 10)
    assert o["estuvo"] == {"Lugar público": 21}  # pisar el límite un instante no corta la cuenta
    pisa(o, 10, 5), pisa(o, 80, 9), pisa(o, 50, 5)
    assert o["estuvo"] == {"Lugar público": 21, "Lugar restringido": 2}, o  # volver no suma: vale la vez que más se quedó
    pisa(o, 10, 2)
    assert o["entro"][0] == "Lugar público"  # el nombre que se muestra tampoco salta por pisar el límite
    o = uno("car")
    pisa(o, 50, 30)
    assert "estuvo" not in o and o["zonas"] == ["Lugar público"]  # ya estaba estacionado
    v.giro = 5
    pisa(o, 100, 10)
    assert "estuvo" not in o  # giró la cámara
    pisa(o, 10, 3)
    o["quieto"] = next(reloj)
    pisa(o, 10, 20)
    assert o["estuvo"] == {"Lugar restringido": 20}, o  # cuenta desde que se detuvo
    v.giro = 0
    v.c["ruta"], ronda.CAMARAS["fija"], o = "/x", {}, {"caja": (60, 0, 80, 50)}
    ronda.leer_json = lambda r: None
    v.zonificar(o, 0)
    assert "avisa" not in o and v.lugar(o["caja"]) is None  # está girando: no se sabe
    ronda.leer_json = lambda r: [.2, .1, .5, .5]
    assert [round(k, 3) for k in v.lugar(o["caja"])] == [.27, .75]
    ronda.leer_json = leer
    pisos_vivos["pintado"].clear()
    del ronda.CAMARAS["fija"]
    v, nv, ids = Vista("x", "x", {"ancho": 640, "alto": 360}, None, None), np.zeros((540, 640), np.uint8), []
    v.anotar = lambda o, *_: ids.append((o["id"], o["placa"]))
    gato = lambda *_: [("cat", .6, (.25, .25, .75, .75)), ("dog", .2, (0, 0, 1, 1))]
    for ahora in (100, 103):
        v.movidas = [(0, .5, .1, .7)]
        v.segunda(nv, ahora)
        assert preguntar(v, gato) and not preguntar(v, gato) and v.hallado[2] == [("cat", .6, (80, 120, 240, 280))]
        v.movidas = []
        v.segunda(nv, ahora + 1)
    assert len(v.seguidor.objetos) == 1 and [k for _, k in ids] == [1, 2] and ids[0][0] == ids[1][0] and v.seguidor.objetos[0]["seguridad"] == .6
    v.movidas = [(.2, .4, .3, .6)]
    v.segunda(nv, 104.5)
    assert not v.pedido or v.pedido[3] != (160, 180)  # ahí ya se está siguiendo algo
    v.movidas = [(.5, .5, .6, .7)]
    v.segunda(nv, 105)
    assert v.pedido[3] == (352, 216)  # lo que nunca se miró va primero
    preguntar(v, gato)
    v.giro = 106
    v.segunda(nv, 106)
    assert len(ids) == 2  # la cámara giró: esa respuesta ya no sirve
    v.cuadro, v.hora, v.entera, antes = nv, 200, 200 - ENTERA, len(v.miradas)
    assert recorrer([v], 200) is v and preguntar(v, lambda _: [("person", .9, (.5, .5, .75, 1))]) and v.hallado[2] == [("person", .9, (.5 * v.ancho, .5 * v.alto, .75 * v.ancho, v.alto))] and len(v.miradas) == antes, v.hallado
    v.hallado, v.pedido = None, (200, nv, (0, 0, v.ancho, v.alto), None)
    assert preguntar(v, gato) and not v.hallado  # animales, solo donde hubo movimiento
    assert not recorrer([v], 201) and not recorrer([v], 200 + 2 * ENTERA)  # recién la miró; y sin imagen nueva no hay nada que mirar
    v.pedido = (100, nv, (0, 0, 320), (0, 0))
    assert preguntar(v, lambda *_: None) and not v.hallado  # sin segunda mirada todo sigue igual
    global DATOS
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(d + "/fotos")
        real, DATOS, h = (DATOS, ronda.detectar), d, Historial(d + "/m.db")
        ronda.detectar = lambda *_: hay
        falso = type("M", (), {"todas": 0, "celdas": 0, "mueve": False, "pasar": lambda s, *_: s.da})

        def mirar(v, desde, hasta, cosas, movidas=(), girando=False):
            nonlocal hay
            hay, v.mov.da = cosas, (list(movidas), girando)
            for k in range(desde, hasta):
                v.pasar(nv, 1000 + k / CADA, True)
            return [(e["label"], e["end_time"] is None) for e in h.eventos({"cameras": v.nombre})]

        def nueva(nombre):
            v = Vista(nombre, "x", {"ancho": 640, "alto": 360, "ruta": ""}, h, None)
            v.mov = falso()
            mirar(v, 0, 1, [], girando=True)
            return v

        hay, ahi, alla = [], (100, 100, 140, 150), (300, 100, 340, 150)
        bolso, pasa = lambda caja, seguro=.9, q=24: [(q, seguro, caja)], [(0, 0, 1, 1)]
        v = nueva("apagada")
        assert mirar(v, 100, 130, bolso(ahi), pasa) == [] and not v.seguidor.objetos  # la llave viene apagada
        assert mirar(v, 200, 230, bolso(ahi, q=7), pasa) == []
        ajustes_vivos["otros"] = 1
        v = nueva("estaba")
        assert mirar(v, 1, 40, bolso(ahi)) == [] and mirar(v, 40, 3000, bolso(ahi), pasa) == []  # estaba al arrancar: aunque pase gente por delante
        mirar(v, 3000, 3100, [], pasa)
        assert mirar(v, 3100, 3200, bolso(ahi), pasa) == [] and mirar(v, 3200, 3230, bolso(alla), pasa) == [("backpack", True)]  # lo taparon y se volvió a ver: no es nuevo; en otro lado, sí
        assert mirar(nueva("luz"), 100, 400, bolso(ahi)) == [] and mirar(nueva("duda"), 100, 130, bolso(ahi, .75), pasa) == []
        v = nueva("aparece")
        assert mirar(v, 100, 130, bolso(ahi), pasa) == [("backpack", True)] and mirar(v, 130, 20000, bolso(ahi), pasa) == [("backpack", False)]
        e = h.eventos({"cameras": "aparece"})[0]
        assert e["end_time"] - e["start_time"] < 2 * QUIETO  # apoyada una hora: un solo registro, y corto
        mirar(v, 20000, 20100, [], pasa)
        assert len(mirar(v, 20100, 20200, bolso(ahi), pasa)) == 1 and h.hacer("SELECT visto FROM eventos WHERE camara = 'aparece'")[0][0] == e["end_time"]
        v = nueva("mueve")
        mirar(v, 1, 1000, bolso(ahi))
        for k in range(8):  # estaba, y alguien se la lleva
            r = mirar(v, 1000 + 2 * k, 1002 + 2 * k, bolso((100 + 15 * k, 100, 140 + 15 * k, 150)), pasa)
        assert r == [("backpack", True)] and h.eventos({"cameras": "mueve"})[0]["start_time"] > 1200
        v = nueva("gira")
        mirar(v, 1, 1000, bolso(ahi))
        for k in range(8):  # se corre en la imagen, pero lo que se mueve es la cámara
            mirar(v, 1000 + 2 * k, 1002 + 2 * k, bolso((100 + 15 * k, 100, 140 + 15 * k, 150)), girando=True)
        assert mirar(v, 1016, 1100, bolso((205, 100, 245, 150)), pasa) == []
        assert [mirar(nueva(str(q)), 100, 130, bolso(ahi, q=q), pasa)[0][0] for q in QUE if q] == [n for q, n in QUE.items() if q]
        ajustes_vivos["otros"], (DATOS, ronda.detectar) = 0, real
    dia = 86400
    t = lambda ruta, hace, mov: {"ruta": ruta, "camara": "a", "desde": 100 * dia - hace * dia - 10, "hasta": 100 * dia - hace * dia, "movimiento": mov}
    tramos = [t("hoy", 1, 0), t("quieto", 4, 0), t("mueve", 4, 3), t("viejo", 8, 3), t("persona", 8.5, 0), t("vencido", 31, 0)]
    pasó = {"a": [(tramos[4]["desde"] - 12, tramos[4]["desde"] - 5), (tramos[5]["desde"], tramos[5]["hasta"])]}
    assert sobran(tramos, pasó, AJUSTES, 100 * dia) == ["quieto", "viejo", "vencido"]
    assert sobran(tramos, pasó, AJUSTES, 100 * dia, {"a": [(tramos[5]["desde"] + 2, tramos[5]["desde"] + 4)], "b": [(0, 1e9)]}) == ["quieto", "viejo"]
    p = lambda *caja, corte=False, seguro=.9: ("person", seguro, caja, corte)
    entera, tira, cabeza = p(526, 0, 971, 720), p(526, 0, 719, 720, corte=True, seguro=.99), p(680, 90, 1000, 410, corte=True)
    assert cortada(tira[2], (0, 0, 720), 1280, 720) and not cortada(entera[2], (280, 0, 720), 1280, 720) and not cortada((0, 0, 300, 720), (0, 0, 720), 1280, 720)
    assert sin_partes([tira, entera, cabeza], []) == [entera[:3]] and len(sin_partes([entera, p(100, 0, 300, 700)], [])) == 2
    sigue = [{"que": "person", "caja": entera[2]}]
    assert sin_partes([cabeza, tira], sigue) == [("person", .99, entera[2])] and sin_partes([cabeza], []) == [cabeza[:3]] and len(sin_partes([p(100, 0, 300, 700, corte=True)], sigue)) == 1
    assert rangos([{"desde": 0, "hasta": 10}, {"desde": 11, "hasta": 20}, {"desde": 100, "hasta": 110}]) == [[0, 20], [100, 110]]
    with tempfile.TemporaryDirectory() as d:
        h = Historial(d + "/x/m.db")
        h.hacer("INSERT INTO eventos(id, camara, que, desde, visto, seguridad) VALUES('1-a', 'c', 'person', 10, 20, .8)")
        assert len(h.eventos({"in_progress": "1", "labels": "person"})) == 1 and not h.eventos({"cameras": "z"}) and not h.eventos({"after": "11"})
        h.hacer("UPDATE eventos SET nombre = 'Ana', zonas = '[\"Portón\"]', desde = ?", time.mktime((2026, 12, 29, 23, 30, 0, 0, 0, -1)))
        hay = lambda **q: len(h.eventos(q))
        assert hay(ids="x,1-a") == 1 and not hay(ids="")
        assert hay(zona="Portón", sub_labels="Ana", sinver="1") == 1 and not hay(zona="Port") and not hay(sub_labels="Eva")
        assert [hay(de=a, a=b) for a, b in (("22:00", "06:00"), ("06:00", "22:00"), ("23:30", ""), ("", "23:30"), ("23:00", "23:31"))] == [1, 0, 1, 0, 1]
        base_datos, sin_caras = DATOS, ajustes_vivos.get("caras")
        DATOS, ajustes_vivos["caras"] = d + "/fotos_de", False
        os.makedirs(DATOS + "/fotos")
        otra = Historial(d + "/foto.db")
        w, gris = Vista("w", "x", {"ancho": 640, "alto": 360, "ruta": ""}, otra, None), np.full((360, 640, 3), 90, np.uint8)
        w.seguidor.sumar("person", .8, (320, 90, 480, 270), 50)
        o = w.seguidor.objetos[0]
        o.update(seguridad=.8, avisa=1, zonas=[])
        w.anotar(o, gris, 52, 51)
        e = otra.eventos({})[0]
        assert (e["foto"], e["caja"]) == (51, [.5, .25, .75, .75]) and os.path.getsize(f"{DATOS}/fotos/{o['id']}-grande.jpg")  # la foto entera, dónde está el recuadro en ella y de cuándo es
        o["ahora"] = .81
        w.anotar(o, gris, 60)
        assert otra.eventos({})[0]["foto"] == 51  # apenas mejor: sigue la misma foto
        o["ahora"] = .95
        w.anotar(o, gris, 61)
        assert otra.eventos({})[0]["foto"] == 61
        DATOS, ajustes_vivos["caras"] = base_datos, sin_caras
        # ponerle nombre a una persona desde su detección
        class Quien:  # la cara la describen dos puntos de la imagen
            feature = lambda s, img: np.array([[float(img[20, 20, 0]), float(img[90, 90, 0])]], np.float32) + 1
        global caras, historial
        antes_, c = globals().get("caras"), Caras()
        antes_h, historial, caras = globals().get("historial"), otra, c
        c.CARPETA, c.sabe, c.quien = d + "/caras", {}, Quien()
        def cara(nombre, a, b):
            os.makedirs(os.path.dirname(f"{c.CARPETA}/{nombre}"), exist_ok=True)
            img = np.zeros((112, 112, 3), np.uint8)
            img[:56], img[56:] = a, b
            cv2.imwrite(f"{c.CARPETA}/{nombre}.png", img), os.replace(f"{c.CARPETA}/{nombre}.png", f"{c.CARPETA}/{nombre}.jpg")
        cara("_sin_nombre/5.10-aaaaaa", 200, 0), cara("_sin_nombre/6.10-bbbbbb", 200, 20), cara("_sin_nombre/7.10-cccccc", 0, 200), cara("_sin_nombre/8.10-dddddd", 100, 220)
        for k in "abcd":
            otra.hacer("INSERT INTO eventos(id, camara, que, desde) VALUES(?, 'c', 'person', 5)", "5-" + k * 6)
        nombres = lambda: [f[0] for f in otra.hacer("SELECT nombre FROM eventos WHERE id LIKE '5-%' ORDER BY id")]
        nombra = lambda i, n: responder("POST", ["events", i, "quien"], {}, json.dumps({"nombre": n}).encode())
        assert nombra("5-aaaaaa", "Ana") == {"caras": 1, "otras": 1} and nombres() == ["Ana", "Ana", None, None]
        assert c.fotos("Ana") == ["5.10-aaaaaa.jpg", "6.10s-bbbbbb.jpg"] and len(c.sabe["Ana"]) == 2  # la s: se sumó sola, y no sirve para sumar otras
        assert nombra("5-bbbbbb", "Eva") == {"caras": 1, "otras": 0} and nombres()[:2] == ["Ana", "Eva"] and c.fotos("Eva") == ["6.10-bbbbbb.jpg"]  # corregida a mano
        assert nombra("5-bbbbbb", "") == {"caras": 1, "otras": 0} and nombres()[1] is None and c.personas() == ["Ana"] and "6.10-bbbbbb.jpg" in c.fotos(c.SIN)
        assert pedido_caras("POST", "Leo", ["es", "7.10-cccccc.jpg"], b"") == {"otras": 1} and nombres()[2:] == ["Leo", "Leo"]
        for malo in ("../x", "_x", "train", "<x>"):
            try:
                nombra("5-aaaaaa", malo)
            except ValueError:
                continue
            raise AssertionError(malo)
        assert nombra("9-zzzzzz", "Ana") == ({"message": "no existe"}, 404)
        historial, caras = antes_h, antes_
        h.hacer("UPDATE eventos SET desde = 10, revisado = 1")
        assert not hay(sinver="1") and Historial(d + "/x/m.db").eventos({})[0]["revisado"]
        h.hacer("UPDATE eventos SET hasta = NULL")
        largo = [{"ruta": str(k)} for k in range(4320)]
        assert acelerar(largo)[0].count("file ") == 1440 and acelerar(largo[:360])[0].count("file ") == 360
        for k in range(3):
            h.hacer("INSERT INTO tramos VALUES(?, 'c', ?, ?, 0, NULL, NULL)", str(k), k * 10, k * 10 + 10)
        h.hacer("UPDATE tramos SET movimiento = 4 WHERE ruta = '2'")
        assert linea(h, "c", 5, 65, 20) == {"grabado": [20, 0, 0], "movido": [10, 0, 0], "eventos": [{"id": "1-a", "que": "person", "desde": 10, "hasta": 20}]}, linea(h, "c", 5, 65, 20)
        assert not h.eventos({})[0]["guardado"] and h.eventos({})[0]["caja"] is None
        c = conserva(h, "c", 0, 30, AJUSTES)
        assert c == {"dias": 30, "hay": True, "guardado": "", "que": ["person"], "motivos": [["todo", 30 + 3 * dia], ["movimiento", 30 + 7 * dia], ["personas", 30 + 30 * dia]]}, c
        for a in (AJUSTES, {**AJUSTES, "personas": 5}, {**AJUSTES, "todo": 40}):  # lo que se cuenta es lo que después se borra
            fin = max(m[1] for m in conserva(h, "c", 21, 29, a)["motivos"])
            assert [len(sobran(h.hacer("SELECT * FROM tramos WHERE ruta = '2'"), {"c": [(10, 20)]}, a, fin + s)) for s in (-1, 1)] == [0, 1]
        h.hacer("UPDATE eventos SET descartada = 1")
        assert [m[0] for m in conserva(h, "c", 0, 30, AJUSTES)["motivos"]] == ["todo", "movimiento"] and not conserva(h, "z", 0, 30, AJUSTES)["hay"]
        h.hacer("UPDATE eventos SET descartada = 0")
        h.hacer("INSERT INTO guardados(camara, desde, hasta, evento) VALUES('c', 12, 18, '1-a')")
        assert conserva(h, "c", 0, 30, AJUSTES)["guardado"] == "parte" and conserva(h, "c", 11, 19, AJUSTES)["guardado"] == "todo" and not conserva(h, "c", 11, 19, AJUSTES)["motivos"]
        assert [t["ruta"] for t in h.hacer(MAS_VIEJOS)] == ["0", "2"] and h.eventos({})[0]["guardado"]
        global GRABACIONES
        GRABACIONES, antes = d, GRABACIONES
        for k in range(3):
            with open(f"{d}/{k}", "wb") as f:
                f.write(bytes(100))
        assert pasados(h, "c", 150) == ["0"] and pasados(h, "c", 200) == [] and pasados(h, "c", 50) == ["2", "0"] and not pasados(h, "otra", 0)
        with sqlite3.connect(d + "/vieja.db") as vieja:  # como la dejó la versión de antes de los casos
            vieja.execute("CREATE TABLE guardados(id INTEGER PRIMARY KEY, camara TEXT, desde REAL, hasta REAL, nombre TEXT, evento TEXT UNIQUE)")
            vieja.execute("INSERT INTO guardados VALUES(7, 'c', 12, 18, 'Uno', '1-a')")
        vieja.close()

        for _ in range(2):
            historial = Historial(d + "/vieja.db")
            assert [tuple(g) for g in historial.hacer("SELECT * FROM guardados")] == [(7, "c", 12, 18, "Uno", "1-a", None)]
        pide = lambda ruta, **datos: responder("POST", ruta.split("/"), {}, json.dumps(datos).encode())
        mira = lambda ruta, **q: responder("GET", ruta.split("/"), q, b"")
        nada = ({"message": "no existe"}, 404)
        historial.hacer("INSERT INTO eventos(id, camara, que, nombre, desde) VALUES('5-e', 'c', 'cat', 'Michi', 1)")
        uno = lambda: next((e["label"], e["era"], e["sub_label"], e["descartada"], e["data"]["description"]) for e in historial.eventos({"id": "5-e"}))
        pide("events/5-e/description", description="Marcada a mano: en realidad era un perro.", que="dog"), pide("events/5-e/nombre", nombre="Toby")
        pide("events/5-e/description", description="lo dice el sistema", descartada=True, solo=True), pide("events/5-e/nombre", nombre="Otro", solo=True)
        assert uno() == ("dog", "cat", "Toby", False, "Marcada a mano: en realidad era un perro.")  # lo automático no pisa lo humano
        pide("nombres", de="Toby", a="Tobi")
        assert uno()[2] == "Tobi"
        pide("events/5-e/description", description="Marcada a mano", que="person"), pide("events/5-e/nombre", nombre="Ana")
        assert uno()[:3] == ("person", "cat", None)  # a una persona no se le pone nombre así
        pide("events/5-e/description", description=None, que="cat")
        assert uno() == ("cat", "cat", None, False, None)
        try:
            pide("events/5-e/description", description="x", que="<x>")
            raise AssertionError("tipo")
        except ValueError:
            pass
        assert mira("casos") == []
        todas["c"] = todas["b"] = None
        malo = "<script>'\"; --"
        uno, dos = pide("casos", nombre=malo, notas=malo * 300)["id"], pide("casos", nombre="  Dos  ")["id"]
        assert mira(f"casos/{uno}")["nombre"] == malo and len(mira(f"casos/{uno}")["notas"]) == 2000 and mira(f"casos/{dos}")["nombre"] == "Dos"
        assert pide("guardados", camara="c", desde=12, hasta=18, evento="1-a") == {"id": 7}  # ya estaba: es el mismo
        otro = pide("guardados", camara="b", desde=2, hasta=8)["id"]
        assert pide(f"casos/{uno}/agregar", guardado=7) == pide(f"casos/{uno}/agregar", guardado=otro) == {"id": uno}
        assert [g["id"] for g in mira(f"casos/{uno}")["guardados"]] == [otro, 7] and [(c["cuantos"], c["desde"], c["hasta"]) for c in mira("casos")] == [(0, None, None), (2, 2, 18)]
        pide(f"casos/{dos}/agregar", guardado=otro)  # se muda de caso
        assert [c["cuantos"] for c in mira("casos")] == [1, 1] and pide(f"casos/{uno}/sacar", guardado=otro) == nada and pide(f"casos/{dos}/sacar", guardado=otro) == {"id": dos}
        assert pide("casos/99/agregar", guardado=7) == pide(f"casos/{uno}/agregar", guardado=99) == mira("casos/99") == pide("casos/99", nombre="x") == nada and mira(f"casos/{uno}")["guardados"]
        historial.hacer("INSERT INTO tramos SELECT value, 'c', value * 10, value * 10 + 10, 0, NULL, NULL FROM json_each('[0, 1, 2]')")
        assert mira(f"casos/{uno}", peso="1")["peso"] == 100
        assert pide(f"casos/{uno}", nombre="Otro", notas="") == {"id": uno} and pide(f"casos/{uno}/borrar") == {"id": uno} and mira(f"casos/{uno}") == nada
        assert [(g["id"], g["caso"]) for g in mira("guardados")] == [(7, None), (otro, None)] and pide("casos", nombre="Tres")["id"] > dos
        protege = {"c": [(g["desde"], g["hasta"]) for g in mira("guardados") if g["camara"] == "c"]}
        assert sobran(historial.hacer("SELECT * FROM tramos"), {}, AJUSTES, 100 * dia, protege) == ["0", "2"] and [t["ruta"] for t in historial.hacer(MAS_VIEJOS)] == ["0", "2"]
        for ruta, datos in (("casos/x/borrar", {}), ("casos/1 OR 1/borrar", {}), ("casos", {"nombre": " "}), (f"casos/{dos}/agregar", {"guardado": "x"})):
            try:
                pide(ruta, **datos)
            except ValueError:
                continue
            raise AssertionError(ruta)
        todas.clear()
        GRABACIONES = antes
        h.hacer("UPDATE eventos SET descartada = 1")
        assert not h.eventos({"descartadas": "0"}) and h.eventos({"id": "1-a"})[0]["descartada"]
        assert Historial(d + "/x/m.db").eventos({})[0]["end_time"] == 20  # se cortó la luz con el evento abierto
    with tempfile.TemporaryDirectory() as d:
        h, cuando = Historial(d + "/x/m.db"), lambda dia, hora=12, minuto=0: time.mktime((2026, 12, dia, hora, minuto, 0, 0, 0, -1))
        ver = lambda camara="", dias=7, ahora=cuando(29, 12), **a: estadisticas(h, camara, dias, ahora, {**AJUSTES, **a}, {"c": 0, "z": 0})
        vacio = ver()
        assert vacio["inicio"] is None and vacio["antes"] is None and not any(vacio[k] for k in ("que", "dias", "horas", "camaras", "falsas", "movimiento"))
        anota = lambda *filas: [h.hacer("INSERT INTO eventos(id, camara, que, desde, visto, descartada) VALUES(?,?,?,?,?,?)", f"{t}{c}{q}", c, q, t, t, x) for t, c, q, x in filas]
        anota((cuando(27, 23, 59), "c", "person", 0), (cuando(28, 0, 1), "c", "dog", 0), (cuando(28, 0, 2), "c", "person", 1), (cuando(29, 0), "z", "person", 0), (cuando(29, 11), "z", "ladrido", 0))
        r = ver()
        assert r["dias"] == {"2026-12-27": 1, "2026-12-28": 1, "2026-12-29": 2} and r["horas"] == {"00": 2, "11": 1, "23": 1} and r["que"] == {"dog": 1, "ladrido": 1, "person": 2} and r["camaras"] == {"c": 2, "z": 2} and r["falsas"] == {"c": 1}
        h.hacer("UPDATE eventos SET zonas = ?", '["Patio", "Vereda"]')
        assert ver()["lugares"] == {z: {"2026-12-27": 1, "2026-12-29": 1} for z in ("Patio", "Vereda")} and list(ver("z")["lugares"]["Patio"]) == ["2026-12-29"] and not r["lugares"]  # ni la descartada ni el perro
        assert r["antes"] is None and r["inicio"] == cuando(27, 23, 59) and r["desde"] == cuando(23, 0)
        assert ver("c")["dias"] == {"2026-12-27": 1, "2026-12-28": 1} and not ver("z")["falsas"] and ver(dias=1)["horas"] == {"00": 1, "11": 1}
        assert ver(dias=1)["antes"] is None and ver("c", 1)["antes"] == {"dog": 1} and ver("c", 1, cuando(29, 0) + 30)["antes"] == {}  # z es más nueva; se compara hasta la misma hora
        for k, (hace, mov) in enumerate(((1, 0), (2, 3), (2.5, 0), (2.6, 0), (4, 9))):
            h.hacer("INSERT INTO tramos VALUES(?, 'c', ?, ?, ?, NULL, NULL)", str(k), cuando(29) - hace * 86400, cuando(29) - hace * 86400 + 10, mov)
        assert ver()["movimiento"] == {"c": [40, 10]} and ver(dias=1)["movimiento"] == {} and ver(todo=7)["movimiento"] == {"c": [50, 20]} and ver()["dias_movimiento"] == 3
        anota(*((cuando(x, 0), c, "car", 0) for x in range(16, 23) for c in "cz"))
        h.hacer("INSERT INTO tramos VALUES('v', 'z', ?, ?, 0, NULL, NULL)", cuando(15), cuando(15) + 10)
        assert ver()["antes"] == {"car": 14} and ver("z")["antes"] == {"car": 7} and ver(personas=10)["antes"] is None and ver(personas=10)["inicio"] == cuando(19) and ver(dias=30)["antes"] is None
        h.hacer("DELETE FROM eventos WHERE desde = ?", cuando(18, 0))
        assert ver()["antes"] is None  # un día sin nada: estuvo apagado
        for malo in (("x", 7), ("c", 8), ("", 0)):
            try:
                ver(*malo)
            except ValueError:
                continue
            raise AssertionError(malo)
    unas = {"camara1": {**camaras.GENERAL, **camaras.modelos()["JA-A12"], "usuario": None, "host": "H", "clave": "C", "titulo": "A"},
             "camara2": {**camaras.GENERAL, **camaras.modelos()["XM535_X6E-WEQ_8M"], "usuario": "U", "host": "H", "clave": "C", "titulo": "B"}}
    f = para_go2rtc(unas, {"H": "1.2.3.4", "C": "a@b", "U": "pepe"})["streams"]
    assert f["camara1"][0] == "rtsp://admin:a%40b@1.2.3.4:554/live/ch00_0" and list(f) == ["camara1", "camara1_vivo", "camara2_habla", "camara2_doble", "camara2", "camara2_fija"] and "user=pepe_password=a%40b" in f["camara2_doble"][0] and "scale_vaapi=1536:864:" in f["camara2_fija"][0]
    assert {n: v[0] for n, v in vistas(unas).items()} == {"camara1": "A", "camara2": "B móvil", "camara2_fija": "B fija"}
    dos = para_go2rtc({"camara6": {**unas["camara2"], "video_fija": "", **camaras.modelos()["IPC_GK7201V200_G6-WEQ_S38"]}}, {"H": "1.2.3.4", "C": "x", "U": "pepe"})["streams"]
    assert "channel=0" in dos["camara6_doble"][0] and "channel=1" in dos["camara6_otra"][0] and "camara6_otra -vf scale" in dos["camara6_fija"][0] and "camara6_doble -vf scale" in dos["camara6"][0]
    assert "camara2_doble -vf crop=iw:ih/2:0:ih/2,scale" in f["camara2"][0] and "camara2_doble -vf crop=iw:ih/2:0:0,scale" in f["camara2_fija"][0]
    telefono = {**camaras.GENERAL, **camaras.modelos()["telefono"], "titulo": "T"}
    assert para_go2rtc({"camara5": telefono}, {})["streams"]["camara5"] == [] and not responde(telefono)
    muda = para_go2rtc({"camara1": {**unas["camara1"], "sonido": False}}, {"H": "1.2.3.4", "C": "x"})["streams"]
    assert muda["camara1"][0].endswith("ch00_0#media=video") and "audio" not in muda["camara1_vivo"][0] and "audio=aac" in f["camara1_vivo"][0] and "#" not in f["camara1"][0]
    probar_hablar(unas, f)
    v = lambda hora: type("V", (), {"hora": hora, "c": hora})
    assert atascadas({"a": v(0), "b": v(290), "c": v(1)}, 300, lambda c: c != 1) == ["a"]
    print("pruebas bien")


def probar_hablar(unas, f):
    assert f["camara2_habla"] == ["dvrip://pepe:a%40b@1.2.3.4:34567?backchannel=1"] and not any("dvrip" in x or "_habla" in x for n, v in f.items() if n != "camara2_habla" for x in v)
    calladas = para_go2rtc({n: {**c, "habla": None} for n, c in unas.items()}, {"H": "1.2.3.4", "C": "a@b", "U": "pepe"})["streams"]
    assert calladas == {n: v for n, v in f.items() if n != "camara2_habla"}  # el video queda igual
    todas.update({n: type("V", (), {"c": c}) for n, (_, c, _) in vistas(unas).items()})
    assert [responder("POST", ["hablar", n], {}, b"nada")[1] for n in ("camara1", "camara2", "camara2_fija", "camara9", "../x")] == [404, 400, 400, 404, 404]
    assert responder("GET", ["hablar", "camara2"], {}, b"")[1] == 404
    todas.clear()
    if not shutil.which("ffmpeg"):
        return print("sin ffmpeg: no se probó hablar")
    pedidos, suena, archivo = [], [0], [""]

    def pedir(metodo, **q):
        pedidos.append((metodo, q))
        if q["src"].startswith("ffmpeg:"):
            archivo[0] = re.fullmatch(r"ffmpeg:(/dev/shm/\w+/voz\.wav)#audio=pcma#input=file", q["src"])[1]
            with wave.open(archivo[0]) as w:
                assert (w.getnchannels(), w.getframerate()) == (1, 8000)
                largos.append(round(w.getnframes() / 8000, 1))
            if suena[0] is None:
                raise OSError("no contesta")
            suena[0] += time.time()
        return {"consumers": [{}] if metodo == "GET" and time.time() < suena[0] else None}

    def mandar(cuerpo, cuanto=0, **k):
        suena[0] = cuanto
        r = hablar("camara2", "pcma", cuerpo, pedir, **k)
        assert not archivo[0] or not os.path.exists(os.path.dirname(archivo[0]))  # se borra siempre
        assert not hablando or not hablando["camara2"].locked()
        return r[1] if isinstance(r, tuple) else 200

    def sonido(segundos, *como):
        with tempfile.NamedTemporaryFile(dir="/dev/shm") as t:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=d={segundos}", *como, t.name], check=True)
            return t.read()

    largos, webm = [], ("-c:a", "libopus", "-f", "webm")
    corto = sonido(.8, *webm)
    for cuerpo in (corto, sonido(.8, "-c:a", "libopus", "-f", "ogg"), sonido(.8, "-c:a", "aac", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4"), sonido(.8, "-c:a", "aac", "-f", "mp4")):
        assert mandar(cuerpo) == 200
    assert all(.7 <= x <= 1 for x in largos) and [m for m, _ in pedidos[:3]] == ["POST", "GET", "POST"] and pedidos[2][1] == {"dst": "camara2_habla", "src": ""}
    assert mandar(sonido(40, *webm)) == 502 and largos[-1] == HABLA  # se recorta; y acá la cámara cortó enseguida
    assert mandar(corto, 60, margen=0) == 502 and pedidos[-1][1]["src"] == ""  # no termina nunca: se la corta
    assert mandar(corto, None) == 502 and pedidos[-1][1]["src"] == ""
    pedidos.clear()
    for malo in (b"", b"nada", b"#EXTM3U\nfile:///etc/passwd", b"\x1aE\xdf\xa3" + b"x" * 5000, b"OggS" + b"\0" * 5000, b"\0\0\0\x18ftypisom" + b"\0" * 5000, corto[:60], sonido(.5, "-c:a", "libvorbis", "-f", "ogg")):
        assert mandar(malo) == 400, malo[:20]
    assert mandar(b"OggS" + b"x" * HABLA_PESO) == 413
    with hablando["camara2"]:
        assert hablar("camara2", "pcma", corto, pedir)[1] == 409
    assert not pedidos  # nada de eso llegó a la cámara


ajustes_vivos, pisos_vivos, todas, arranque, hablando = dict(AJUSTES), {"lugares": [], "pintado": {}}, {}, [0], {}
if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    import cv2, numpy, openvino  # antes que los hilos: así no los cargan varios a la vez
    os.umask(0o077)
    for d in ("fotos", "clips"):
        os.makedirs(f"{DATOS}/{d}", exist_ok=True)
    pisos_vivos = pisos.leer()
    ajustes_vivos, historial, caras, mando = ajustes(), Historial(DATOS + "/historial.db"), Caras(), Mando()
    threading.Thread(target=cuidar_go2rtc, daemon=True).start()
    time.sleep(2)
    todas.update({n: Vista(n, titulo, c, historial, caras) for n, (titulo, c, _) in vistas(ronda.CAMARAS).items()})
    for n, v in todas.items():
        v.start()
        threading.Thread(target=grabar, args=(n, v.c, historial, v), daemon=True).start()
        if v.c["sonido"] and (not v.c["dos_lentes"] or n.endswith("_fija")):
            threading.Thread(target=oir, args=(n, v.c, historial, v), daemon=True).start()
    threading.Thread(target=turnos, daemon=True).start()
    threading.Thread(target=limpiar, args=(historial,), daemon=True).start()
    Servidor(("", 5000), Pedidos).serve_forever()
