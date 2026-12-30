"""Ronda: las cámaras recorren sus paradas y, si aparece una persona, dejan la ronda y la siguen.
Uso: ronda.py (vigila) | ronda.py probar
Todo sale de la página "Cámaras que giran": la cámara da la vuelta y arma una imagen del entorno, el usuario marca áreas y de ahí se calcula el recorrido.
Si se eligió que queden quietas, no hay áreas: se elige adónde apunta cada una con un recuadro del tamaño de lo que ve.
Las cámaras no informan su posición: se ubican comparando lo que ven con esas fotos; las que pueden, además guardan puntos.
Cuatro veces por día repiten la vuelta (amanecer, día, atardecer y noche) para ubicarse con cualquier luz y ver si cambió algo o si las movieron."""
import json, math, os, random, re, shutil, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
import camaras, entorno, opinion, panorama
from entorno import MOMENTOS, corrimiento, pares, rasgos, rasgos_finos, recorrido, situar

DATOS, MOTOR = "/datos", "http://motor:5000"
ESPERA, MANUAL, FIJA, REUBICAR, REINTENTO, CONFIRMAR = 20, 300, 60, 3600, 600, 300  # segundos
QUIETA = 10, 45  # segundos que mira cada parada, al azar entre estos dos
AZAR = random.SystemRandom()  # no se puede adivinar
vuelta_en_curso = threading.Lock()  # nunca dos cámaras a la vez dando la vuelta: siempre queda una vigilando
CAMARAS = camaras.cargar()
ARRIBA = -.2  # inclinación, en radianes, con la cámara levantada al máximo: apenas por encima del horizonte
actividad = {}
IMPOSIBLES = {4, 6, 8, 9, 10, 11, 12, 18, 19, 20, 21, 22, 23, 30, 31, 33, 37}  # tren, elefante...: en una casa siempre es un error
NOMBRES = (  # lo que conoce el modelo, en su orden
    "persona, bicicleta, auto, moto, avión, colectivo, tren, camión, bote, semáforo, hidrante, cartel de pare, parquímetro, banco, "
    "pájaro, gato, perro, caballo, oveja, vaca, elefante, oso, cebra, jirafa, mochila, paraguas, cartera, corbata, valija, frisbee, "
    "esquíes, tabla de nieve, pelota, barrilete, bate, guante de béisbol, patineta, tabla de surf, raqueta, botella, copa, taza, "
    "tenedor, cuchillo, cuchara, bol, banana, manzana, sándwich, naranja, brócoli, zanahoria, pancho, pizza, rosquilla, torta, silla, "
    "sillón, maceta con planta, cama, mesa, inodoro, televisor, computadora portátil, mouse, control remoto, teclado, teléfono, "
    "microondas, horno, tostadora, pileta, heladera, libro, reloj, florero, tijera, oso de peluche, secador de pelo, cepillo de dientes").split(", ")


def sobre(cuerpo, usuario, clave):
    import base64, hashlib
    from datetime import datetime, timezone
    n, t = os.urandom(16), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    b, w = lambda x: base64.b64encode(x).decode(), "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
    d = b(hashlib.sha1(n + t.encode() + clave.encode()).digest())
    return f"""<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Header><Security xmlns="{w}wssecurity-secext-1.0.xsd"><UsernameToken><Username>{usuario}</Username><Password Type="{w}username-token-profile-1.0#PasswordDigest">{d}</Password><Nonce>{b(n)}</Nonce><Created xmlns="{w}wssecurity-utility-1.0.xsd">{t}</Created></UsernameToken></Security></s:Header><s:Body>{cuerpo}</s:Body></s:Envelope>""".encode()


def orden(c, op, cuerpo="", aparte=True):
    """Le manda una orden de movimiento a la cámara. aparte: la da la ronda; si no, es alguien moviéndola a mano y la ronda le deja el control."""
    us = os.environ[c["usuario"]] if c["usuario"] else "admin"
    x = sobre(f'<{op} xmlns="http://www.onvif.org/ver20/ptz/wsdl"><ProfileToken>{c["perfil"]}</ProfileToken>{cuerpo}</{op}>', us, os.environ[c["clave"]])
    with urlopen(Request(c["url"], x, {"Content-Type": "application/soap+xml; charset=utf-8", **({"X-Ronda": "1"} if aparte else {})}), timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def siguiente(esperas, parada, azar=AZAR):
    """Próxima parada, al azar para que nadie pueda aprenderse el recorrido. esperas: cambios que pasaron desde que se miró cada una.
    Las que esperan hace más salen más seguido, y ninguna espera más de tres vueltas."""
    otras = [i for i in range(len(esperas)) if i != parada] or [0]
    tarde = [i for i in otras if esperas[i] >= 3 * len(esperas) - 2]
    if tarde:
        return max(tarde, key=lambda i: esperas[i])
    return azar.choices(otras, [(esperas[i] + 1) ** 2 for i in otras])[0]


def retienen(objetos, fijos, ahora):
    """True si hay una persona que merece frenar la ronda. Las que llevan mucho quietas no la retienen."""
    hay = False
    for o in objetos:
        if o["label"] not in ("person", "person-verified"):  # verified: cara reconocida
            continue
        if not o["stationary"]:
            fijos.pop(o["id"], None)
            hay = True
        elif ahora - fijos.setdefault(o["id"], ahora) <= FIJA:
            hay = True
    return hay


def elegir(cajas, c):
    """El centro de la persona más grande, de 0 a 1 a lo ancho y a lo alto, o None."""
    if not cajas:
        return None
    x1, y1, x2, y2 = max(cajas, key=lambda k: (k[2] - k[0]) * (k[3] - k[1]))
    return (x1 + x2) / 2 / c["ancho"], (y1 + y2) / 2 / c["alto"]


def velocidad(puntos):
    """(puntos por segundo, segundos que se pierden al arrancar) según cuánto se movió con cada duración, o None si no alcanza para saberlo."""
    import numpy as np
    if len(puntos) < 3 or puntos[-1][1] < 40:
        return None
    vel, desde = np.polyfit(*zip(*puntos), 1)
    lejos = max(abs(vel * t + desde - d) for t, d in puntos)
    return (round(float(vel), 1), round(float(-desde / vel), 3)) if vel > 20 and lejos < max(25, .12 * puntos[-1][1]) else None


def trabada(antes, ahora, pedido, final):
    """Si se pidió girar bastante y la vista quedó igual, está contra un tope: devuelve ese lugar. Si no, None."""
    if antes and ahora and abs(pedido) > 250 and abs(ahora[0] - antes[0]) < 60:
        return final if pedido > 0 else 0
    return None


def modelo(guardado=[], candado=threading.Lock()):
    with candado:
        if not guardado:
            import openvino
            guardado.append(openvino.Core().compile_model("/modelos/yolov9-s-320.onnx", "CPU", {"INFERENCE_NUM_THREADS": 4}))
        return guardado[0].create_infer_request()


def detectar(img, c, minimo, zonas=None):
    """Todo lo que el modelo reconoce en la imagen: [(cuál de NOMBRES, seguridad, caja)]. La mira por pedazos cuadrados (x, y, lado): algo puede salir repetido."""
    import cv2, numpy as np
    vistas, pedido = [], modelo()
    for x0, y0, lado in zonas or [((c["ancho"] - c["alto"]) * k // 2, 0, c["alto"]) for k in range(3)]:
        t = cv2.cvtColor(cv2.resize(img[y0:y0 + lado, x0:x0 + lado], (320, 320)), cv2.COLOR_BGR2RGB)
        s = pedido.infer(t.transpose(2, 0, 1)[None].astype(np.float32) / 255)[0][0]
        cual, seguro = s[4:].argmax(0), s[4:].max(0)
        for i in np.flatnonzero(seguro > minimo):
            cx, cy, w, h = (float(v) for v in s[:4, i] * lado / 320)
            vistas.append((int(cual[i]), float(seguro[i]), (x0 + cx - w / 2, y0 + cy - h / 2, x0 + cx + w / 2, y0 + cy + h / 2)))
    return vistas


def localizar(img, c):
    """Cajas de las personas en la imagen. El motor avisa que hay alguien, pero no dice dónde está en este momento."""
    return [caja for cual, _, caja in detectar(img, c, .5) if cual == 0]


def juntar(vistas):
    """Saca lo repetido: lo mismo, casi en el mismo lugar."""
    quedan = []
    area = lambda k: max(k[2] - k[0], 0) * max(k[3] - k[1], 0)
    for v in sorted(vistas, key=lambda v: -v[1]):
        if all(q[0] != v[0] or area((max(q[2][0], v[2][0]), max(q[2][1], v[2][1]), min(q[2][2], v[2][2]), min(q[2][3], v[2][3])))
               < .6 * min(area(q[2]), area(v[2])) for q in quedan):
            quedan.append(v)
    return quedan


def objetos(camara):
    """Para la página «Lo que ve la IA»: todo lo que se reconoce ahora en esa cámara, con la caja de 0 a 1."""
    import cv2, numpy as np
    c = CAMARAS[camara.removesuffix("_fija")]
    ancho, alto = c["ancho"], c["alto"]
    with urlopen(f"{MOTOR}/api/{camara}/latest.jpg?h={alto}&_={time.time()}", timeout=8) as r:
        img = cv2.resize(cv2.imdecode(np.frombuffer(r.read(), np.uint8), 1), (ancho, alto))
    lista = []
    for cual, seguro, (x0, y0, x1, y1) in juntar(detectar(img, c, .5)):
        if cual in IMPOSIBLES or seguro < .6 and cual not in (0, 14, 15, 16):  # con los objetos se equivoca más que con personas y animales
            continue
        nombre, m = NOMBRES[cual], .6 * max(x1 - x0, y1 - y0)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if cual == 0:
            nombre = opinion.nombrar(img[max(int(y - m), 0):int(y + m), max(int(x - m), 0):int(x + m)])
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, ancho), min(y1, alto)
        lista.append({"nombre": nombre, "seguridad": round(seguro * 100), "caja": [x0 / ancho, y0 / alto, (x1 - x0) / ancho, (y1 - y0) / alto]})
    return lista


class Pregunta(BaseHTTPRequestHandler):
    """Solo la alcanzan los otros contenedores: avisos.py pide el ingreso antes de preguntar."""

    def do_GET(self):
        camara = self.path.removeprefix("/objetos/")
        try:
            codigo, b = (200, objetos(camara)) if camara.removesuffix("_fija") in CAMARAS else (404, [])
        except Exception as x:
            print("objetos:", x, flush=True)
            codigo, b = 503, []
        b = json.dumps(b).encode()
        self.send_response(codigo)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


def leer_json(ruta, falta=None):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return falta


def escribir_json(ruta, datos):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta + ".tmp", "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False)
    os.replace(ruta + ".tmp", ruta)


class Camara:
    """Las posiciones son lugares de la imagen del entorno (ver entorno.py)."""

    def __init__(s, nombre):
        s.nombre, s.c = nombre, CAMARAS[nombre]
        s.dir = f"{DATOS}/ronda/{nombre}"
        s.parada, s.esperas, s.queda, s.llego, s.visto, s.fijos, s.tope = -1, [], 0, 0, 0, {}, 0
        s.pos, s.areas, s.paradas, s.guardadas, s.version = [0, 0], [], [], [], None
        s.pano, s.juegos = {}, {}  # juegos: "base" o momento -> (lugares, rasgos) de sus fotos
        s.finas = {}  # lo mismo para ubicarse: juego -> (de qué juego salió, [(lugar, rasgos_finos)])
        s.reintento, s.sospechas, s.sorteos, s.vista, s.vistas = 0, 0, {}, 0, []

    def decir(s, texto):
        print(time.strftime("%H:%M:%S"), s.nombre, texto, flush=True)
        escribir_json(s.dir + "/estado.json", {"texto": texto, "hora": time.time()})

    def pedir(s, op, cuerpo=""):
        if op in ("ContinuousMove", "GotoPreset"):
            s.mirando(None)
        return orden(s.c, op, cuerpo)

    def mirando(s, vista):
        """Le cuenta al motor qué pedazo del entorno se ve, para saber en qué zona está cada cosa: [izquierda, ancho, arriba, alto], o None si no es seguro."""
        if vista != s.vista:
            s.vista = vista
            escribir_json(s.dir + "/mirando.json", vista)

    def pulso(s, px, py=0):
        """Mueve la vista esa cantidad de puntos (derecha y arriba, positivo): solo a los costados o solo en altura, lo que sea mayor."""
        vel = s.c["vel"] if abs(px) >= abs(py) else s.c["velv"]
        dura = min(max(s.c["base"] + max(abs(px), abs(py)) / vel, .05), 2.5)
        x, y = (.5 if px > 0 else -.5, 0) if abs(px) >= abs(py) else (0, .5 if py > 0 else -.5)
        s.girar(x, y, dura)
        anduvo = (dura - s.c["base"]) * vel
        s.pos = [s.pos[0] + 2 * x * anduvo, max(s.pos[1] - 2 * y * anduvo, 0)]

    def girar(s, x, y, dura):
        antes = s.chica()
        try:
            s.pedir("ContinuousMove", f'<Velocity><PanTilt xmlns="http://www.onvif.org/ver10/schema" x="{x}" y="{y}"/></Velocity>')
            time.sleep(dura)
        finally:  # que nunca quede girando sola
            s.pedir("Stop", "<PanTilt>true</PanTilt><Zoom>true</Zoom>")
        s.aquietar(antes)

    def medir(s):
        """Mide cuánto gira con cada orden y lo guarda para esta cámara; si su modelo es nuevo, también para las que vengan."""
        medidas = {}
        for eje, nombre, tamano in ((0, "vel", s.c["ancho"]), (1, "velv", s.c["alto"])):
            puntos, antes = [], rasgos(s.foto())
            for dura in (.1, .17, .25, .35, .5, .9, 1.4):
                ida = []
                for lado in (.5, -.5) if eje == 0 else (-.5, .5):  # va y vuelve, así no llega a ningún tope
                    s.girar(*((lado, 0) if eje == 0 else (0, lado)), dura)
                    ahora = rasgos(s.foto())
                    m = s.correr(antes, ahora)
                    antes = ahora
                    if m:
                        ida.append(m[eje] * (-1 if eje == 0 else 1) * (1 if lado > 0 else -1))
                if len(ida) < 2 or abs(abs(ida[0]) - abs(ida[1])) > .25 * abs(ida[0]) + 12:
                    if abs(sum(ida)) > .2 * tamano:
                        break  # ya se mueve tanto que no se reconoce
                    continue
                if eje == 0 and ida[0] < -8 and ida[1] < -8:  # pidió derecha y fue a la izquierda
                    medidas["reves"] = not s.c["reves"]
                puntos.append((dura, (abs(ida[0]) + abs(ida[1])) / 2))
                if puntos[-1][1] > .45 * tamano:
                    break
            recta = velocidad(puntos)
            if recta:
                medidas[nombre] = recta[0]
                medidas["base"] = recta[1] if "base" not in medidas else (medidas["base"] + recta[1]) / 2
        if "vel" in medidas and "velv" in medidas:
            s.c.update(medidas)
            camaras.guardar(s.dir + "/medidas.json", medidas)
            camaras.aprender(s.c["modelo"], medidas)
        return medidas

    def chica(s):
        import cv2, numpy as np
        return cv2.resize(s.foto(), (320, 180)).astype(np.float32)

    def aquietar(s, antes=None):
        """Espera a que se vea el movimiento y después a que la imagen se quede quieta: el video llega con un atraso que cambia, y a veces se congela."""
        import cv2, numpy as np
        demora, corrio = s.c.get("demora", 1.5), lambda a, b: max(map(abs, cv2.phaseCorrelate(a, b)[0]))
        empezo = time.time()
        time.sleep(demora / 2)
        while antes is not None and time.time() - empezo < 2 * demora and corrio(antes, s.chica()) < 3:
            time.sleep(.3)  # si no se mueve nunca, está en el tope
        a, bien, fin = s.chica(), 0, time.time() + 10
        while bien < 2 and time.time() < fin:
            time.sleep(.6)
            b = s.chica()
            if np.any(a != b):  # dos cuadros idénticos son el mismo: el video está congelado y no dice nada
                bien = bien + 1 if corrio(a, b) < 1 else 0
            a = b

    def foto(s, color=False, camara=None):
        import cv2, numpy as np
        with urlopen(f"{MOTOR}/api/{camara or s.nombre}/latest.jpg?h={s.c['alto']}&_={time.time()}", timeout=8) as r:
            return cv2.imdecode(np.frombuffer(r.read(), np.uint8), 1 if color else 0)

    def correr(s, a, b):
        return corrimiento(a, b, s.c["ancho"], s.c["alto"])

    def finos(s, juego):
        """[(lugar, rasgos_finos)] de las fotos guardadas de ese juego. Los lugares de las otras horas se corrigen con los de la imagen principal, que son los exactos."""
        import cv2
        if juego not in s.juegos:
            return []
        if juego not in s.finas or s.finas[juego][0] is not s.juegos[juego]:
            d, r = s.dir if juego == "base" else f"{s.dir}/{juego}", []
            base = [] if juego == "base" else s.finos("base")
            for i, (x, y, k) in enumerate(s.juegos[juego][0]):
                foto = cv2.imread(f"{d}/fotos/{i:02d}.jpg", 0)
                f = None if foto is None else rasgos_finos(foto)
                u = situar(f, [b for b in base if abs(b[0][0] - x) < 1.2 * b[0][2] * s.c["ancho"] and abs(b[0][1] - y) < s.c["alto"]], s.c["ancho"], s.c["alto"])
                r.append(((*(u or (x, y)), k), f))
            s.finas[juego] = s.juegos[juego], r
        return s.finas[juego][1]

    def ubicar(s):
        """Lugar (x, y) según las fotos del entorno, o None. Primero mira las cercanas: los dos topes se parecen.
        Empieza por las fotos sacadas con la luz de esta hora."""
        if "lente" in s.pano:
            foto = rasgos_finos(s.foto())
            refs = s.finos("base") + s.finos(entorno.luz(time.time()))
            cerca = [r for r in refs if abs(r[0][0] - s.pos[0]) < 1.2 * r[0][2] * s.c["ancho"] and abs(r[0][1] - s.pos[1]) < s.c["alto"]]
            return situar(foto, cerca, s.c["ancho"], s.c["alto"]) or situar(foto, refs, s.c["ancho"], s.c["alto"])
        # mientras se saca la primera imagen del entorno todavía no hay fotos guardadas
        ahora, luz = rasgos(s.foto()), entorno.luz(time.time())
        for cerca in (True, False):
            for juego in sorted(s.juegos, key=lambda j: (j != luz, j != "base")):
                if not cerca and juego not in (luz, "base"):
                    continue
                mejor = (24, None)
                for (x, y, k), r in zip(*s.juegos[juego]):
                    if (abs(x - s.pos[0]) < 1.2 * k * s.c["ancho"] and abs(y - s.pos[1]) < s.c["alto"]) == cerca:
                        m = s.correr(r, ahora)
                        if m and m[2] > mejor[0]:
                            mejor = (m[2], (x - m[0] * k, y - m[1]))
                if mejor[1]:
                    return mejor[1]
        return None

    def al_tope(s, eje):
        """Va al principio de ese eje, que es el punto 0: x, todo a la izquierda; y, todo arriba."""
        if eje == "x":
            x, y, vel, falta = -.5, 0, s.c["vel"], s.pano["largo"] - s.c["ancho"] if s.pano else 6.2 * s.c["ancho"]
        else:
            x, y, vel, falta = 0, .5, s.c["velv"], s.pano["altura"] - s.c["alto"] if "altura" in s.pano else 2.5 * s.c["alto"]
        for _ in range(4):
            s.girar(x, y, min(1.2 * falta / vel + 1, 40))  # de una sola vez: así deja de vigilar el menor tiempo posible
            antes = rasgos(s.foto())
            s.girar(x, y, .6)
            m = s.correr(antes, rasgos(s.foto()))
            if not m or max(abs(m[0]), abs(m[1])) < 12:
                break
        s.pos["xy".index(eje)], s.tope = 0, time.time()

    def mover_a(s, destino):
        """Lleva la vista a ese lugar (x, y) y dice si lo confirmó con la imagen."""
        antes = pedido = None
        for _ in range(14):
            u = s.ubicar()
            punta = trabada(antes, u, pedido, s.pano["largo"] - s.c["ancho"])
            if punta is not None:  # los dos topes se ven iguales: el que no la deja avanzar dice cuál es
                s.pos[0], antes = punta, None
                u = s.ubicar()
            if u:
                s.pos, s.tope = list(u), time.time()
            elif time.time() - s.tope > REUBICAR:
                s.al_tope("y")
                s.al_tope("x")
            dx, dy = destino[0] - s.pos[0], destino[1] - s.pos[1]
            if abs(dx) < 80 and abs(dy) < 60:
                return bool(u)
            if abs(dy) >= 60 and (abs(dx) < 80 or abs(dy) > abs(dx)):
                antes = None
                s.pulso(0, -dy)
            else:
                antes, pedido = u, dx
                s.pulso(dx)
        return False

    def ir(s, i):
        destino, bien = s.paradas[i], False
        if i in s.guardadas:
            s.pedir("GotoPreset", f"<PresetToken>{i + 1}</PresetToken>")
            for _ in range(5):  # tarda en arrancar: se confirma con la imagen que llegó
                s.aquietar()
                u = s.ubicar()
                bien = bool(u) and abs(u[0] - destino[0]) < 100 and abs(u[1] - destino[1]) < 80
                if bien:
                    break
            s.pos = list(destino)
            if u and not bien:  # la cámara perdió la cuenta de sus posiciones: va mirando y se guardan todas de nuevo
                s.guardadas.clear()
                s.pos, bien = list(u), s.mover_a(destino)
        else:
            bien = s.mover_a(destino)
        if bien and s.c["puntos"] and i not in s.guardadas:
            r = s.pedir("SetPreset", f"<PresetName>ronda{i + 1}</PresetName><PresetToken>{i + 1}</PresetToken>")
            if re.search(rf"PresetToken>{i + 1}<", r):
                s.guardadas.append(i)
                s.anotar_ruta()
        s.parada, s.llego, s.queda = i, time.time(), AZAR.uniform(*QUIETA)
        s.esperas = [0 if n == i else e + 1 for n, e in enumerate(s.esperas)]
        s.mirando(s.vistas[i] if bien and s.vistas else None)
        if len(s.paradas) == 1:
            return s.decir("Quieta en su lugar." if bien else "Fui a su lugar, pero no lo pude confirmar con la imagen.")
        s.decir(f"En la parada {i + 1} de {len(s.paradas)}." if bien else f"Fui a la parada {i + 1} de {len(s.paradas)}, pero no la pude confirmar con la imagen.")

    def escala(s, y):
        """Cuánto más ancho es lo que abarca la vista a esa altura."""
        import numpy as np
        return float(np.interp(y, *zip(*s.pano["filas"])))

    def anotar_ruta(s):
        """Guarda las paradas y, para dibujarlas, el pedazo de imagen que abarca cada una, de 0 a 1: izquierda, ancho, arriba, alto."""
        largo, altura = s.pano["largo"], s.pano["altura"]
        vistas = []
        for x, y in s.paradas:
            w = s.c["ancho"] * s.escala(y)
            a = max(x + (s.c["ancho"] - w) / 2, 0)
            vistas.append([a / largo, min(w, largo - a) / largo, y / altura, s.c["alto"] / altura])
        s.vistas = vistas
        escribir_json(s.dir + "/ruta.json", {"paradas": s.paradas, "guardadas": s.guardadas, "vistas": vistas})

    def lugar(s, centro):
        """Lugar (x, y) para que el centro de la vista quede ahí. centro: {x, y} de 0 a 1 en la imagen del entorno; sin nada, el medio."""
        c, (w, h) = centro or {"x": .5, "y": .5}, (s.c["ancho"], s.c["alto"])
        return [round(min(max(c[k] * total - v / 2, 0), total - v)) for k, total, v in (("x", s.pano["largo"], w), ("y", s.pano["altura"], h))]

    def permitido(s, x, y):
        """Solo se mira donde se pidió: el centro de la vista tiene que caer en un área, o cerca."""
        w, h = s.c["ancho"], s.c["alto"]
        return 0 <= x <= s.pano["largo"] - w and 0 <= y <= s.pano["altura"] - h and any(
            a - .25 * w < x + w / 2 < b + .25 * w and c - .25 * h < y + h / 2 < d + .25 * h for a, b, c, d in s.areas)

    def seguir(s, x, y):
        """Centra a la persona que se ve en ese punto de la imagen (de 0 a 1)."""
        dx, dy = (x - .5) * s.c["ancho"] * s.escala(s.pos[1]), (y - .5) * s.c["alto"]
        if abs(x - .5) > .18 and s.permitido(s.pos[0] + dx, s.pos[1]):
            s.pulso(dx)
        elif abs(y - .5) > .28 and s.permitido(s.pos[0], s.pos[1] + dy):
            s.pulso(0, -dy)

    def apuntar(s, x, y):
        """La ve solo la cámara fija, en ese punto de su imagen: lleva la otra hacia ese lado."""
        w, h, (a, b, c, d) = s.c["ancho"], s.c["alto"], s.pano["fija"]
        x = min(max(a * x * w + b - w / 2, 0), s.pano["largo"] - w)
        y = min(max(c * y * h + d - h / 2, 0), s.pano["altura"] - h)
        if (abs(x - s.pos[0]) > .3 * w or abs(y - s.pos[1]) > .4 * h) and s.permitido(x, y):
            s.mover_a((x, y))

    def paso(s):
        ahora = time.time()
        if os.path.exists(s.dir + "/pedido"):
            try:
                s.panorama()
            except Exception:
                s.cargar()  # la que había sigue valiendo
                s.decir("No se pudo sacar la imagen del entorno. Probá de nuevo en unos minutos.")
                raise
            finally:  # recién al terminar: si el programa se reinicia en el medio, la saca de nuevo
                os.remove(s.dir + "/pedido")
        s.actualizar()
        if not s.pano or not encendida() or s.manual() < MANUAL:
            s.llego = 0
            s.mirando(None)
            return
        hay = s.hay_alguien()
        momento = entorno.toca(ahora)
        if (momento and not hay and ahora - s.visto > ESPERA and ahora > s.reintento and ahora >= s.sorteo(*momento)
                and s.cambios().get(momento[0], {}).get("hora", 0) < momento[1] and vuelta_en_curso.acquire(blocking=False)):
            try:
                s.reintento = ahora + REINTENTO * AZAR.uniform(.5, 1.5)  # si se interrumpe o hay que confirmar, prueba de nuevo más tarde
                s.revisar(momento[0])
            finally:
                vuelta_en_curso.release()
            s.llego = 0
        elif not s.paradas:
            s.visto = ahora if hay else s.visto
        elif hay:
            if ahora - s.visto > ESPERA:
                s.decir("Siguiendo a una persona.")
            s.visto = ahora
            donde = elegir(localizar(s.foto(True), s.c), s.c)
            if donde:
                s.seguir(*donde)
            elif s.pano.get("fija"):
                donde = elegir(localizar(s.foto(True, s.c["fija"]), s.c), s.c)
                if donde:
                    s.apuntar(*donde)
        elif ahora - s.visto > ESPERA and ahora - s.llego > s.queda and (len(s.paradas) > 1 or s.llego <= s.visto):
            s.ir(siguiente(s.esperas, s.parada))
        elif len(s.paradas) == 1 and s.vista is None and ahora - s.llego > CONFIRMAR:
            s.confirmar()

    def confirmar(s):
        """Está quieta pero no se pudo confirmar adónde mira: prueba de nuevo, y gira solo si está corrida."""
        s.llego, u = time.time(), s.ubicar()
        if u and abs(u[0] - s.paradas[0][0]) < 150 and abs(u[1] - s.paradas[0][1]) < 120:
            s.pos = list(u)
            s.mirando(s.vistas[0])
            s.decir("Quieta en su lugar.")
        elif u:
            s.ir(0)

    def sorteo(s, momento, desde, dura):
        """A qué hora saca hoy esa imagen: al azar dentro del rato que tiene esa luz, distinta cada día y en cada cámara."""
        if (momento, desde) not in s.sorteos:
            s.sorteos = {(momento, desde): desde + AZAR.uniform(0, .8 * dura)}
        return s.sorteos[momento, desde]

    def hay_alguien(s):
        ahora = time.time()
        vistas = actividad.get(s.nombre, []) + actividad.get(s.c.get("fija"), [])
        return retienen([o for o in vistas if o["label"] == "person-verified" or opinion.vale(o["id"], ahora)], s.fijos, ahora)

    def manual(s):
        with urlopen(re.sub("/onvif.*", "/manual", s.c["url"]), timeout=5) as r:
            return float(r.read())

    def cambios(s):
        return leer_json(s.dir + "/cambios.json", {})

    def leer_fotos(s, juego):
        """(fotos, lugares, rasgos) guardados, o None. juego: "base" o un momento."""
        import cv2
        d = s.dir if juego == "base" else f"{s.dir}/{juego}"
        lugares = leer_json(d + "/panorama.json", {}).get("lugares", [])
        fotos = [cv2.imread(f"{d}/fotos/{i:02d}.jpg", 0) for i in range(len(lugares))]
        return (fotos, lugares, [rasgos(f) for f in fotos]) if fotos else None

    def guardar_fotos(s, d, fotos, lugares, sol, pano):
        import cv2
        shutil.rmtree(d + "/fotos", ignore_errors=True)
        os.makedirs(d + "/fotos")
        for k, f in enumerate(fotos):
            cv2.imwrite(f"{d}/fotos/{k:02d}.jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 92])
        f, w, h = sol["f"], s.c["ancho"], s.c["alto"]
        todo = panorama.unir(fotos, sol, (-w / 2 / f, min(pano["lente"]["tilt"]) - h / 2 / f, pano["largo"] / f, pano["altura"] / f))
        cv2.imwrite(d + "/panorama.jpg", todo, [cv2.IMWRITE_JPEG_QUALITY, 85])
        escribir_json(d + "/panorama.json", {**pano, "lugares": lugares, "sacada": time.time()})

    @staticmethod
    def lugares_de(sol, filas, arriba):
        """Lugares (ver entorno.py) según hacia dónde apuntaba cada foto. arriba: inclinación de la vuelta más alta."""
        import math
        alturas = [((t - arriba) * sol["f"], 1 / math.cos(t)) for t in sol["tilt"]]
        return [[min(max(float(p), 0), sol["fin"]) * sol["f"], *alturas[n]] for p, n in zip(sol["pan"], filas)]

    def cargar(s):
        s.pano, s.juegos = leer_json(s.dir + "/panorama.json", {}), {}
        if "lente" not in s.pano:  # todavía no sacó la imagen, o es de cuando se armaba de otra forma
            s.pano = {}
            return
        for j in ("base", *MOMENTOS):
            f = s.leer_fotos(j)
            if f:
                s.juegos[j] = f[1:]

    def actualizar(s):
        """Vuelve a calcular el recorrido si cambiaron las áreas."""
        quieta = encendida() == "quietas"
        try:
            version = quieta, os.stat(s.dir + ("/casa.json" if quieta else "/areas.json")).st_mtime
        except FileNotFoundError:
            version = quieta, 0
        if not s.pano or version == s.version:
            return
        largo, altura = s.pano["largo"], s.pano["altura"]
        s.areas = [(a["desde"] * largo, a["hasta"] * largo, a.get("arriba", 0) * altura, a.get("abajo", 1) * altura) for a in leer_json(s.dir + "/areas.json", [])]
        s.paradas = recorrido(s.areas, largo, altura, s.c["ancho"], s.c["alto"], s.escala)
        if quieta:  # una sola parada, donde la apuntaron; a una persona la puede seguir por todos lados
            s.areas, s.paradas = [(0, largo, 0, altura)], [s.lugar(leer_json(s.dir + "/casa.json", None))]
        vieja = leer_json(s.dir + "/ruta.json", {})
        s.guardadas = vieja.get("guardadas", []) if vieja.get("paradas") == [list(p) for p in s.paradas] else []
        s.anotar_ruta()
        s.version, s.parada, s.esperas, s.llego = version, -1, [0] * len(s.paradas), 0
        s.decir("Yendo a su lugar." if quieta else f"Recorrido nuevo de {len(s.paradas)} paradas." if s.paradas else "Sin áreas: la cámara se queda quieta.")

    def fila(s, cuidar=False):
        """Da la vuelta de tope a tope a la altura en que está: (fotos en color, lugares a lo ancho, rasgos).
        Con cuidar, la corta y devuelve None si aparece alguien o la mueven a mano."""
        empezo = time.time()
        s.al_tope("x")
        ancho, fotos, xs, refs, pasos, quieta = s.c["ancho"], [], [], [], [], 0
        while len(fotos) < 30:
            if cuidar and (s.hay_alguien() or s.manual() < time.time() - empezo):
                return None
            f = s.foto(color=True)
            r = rasgos(f)
            if fotos:
                m = s.correr(refs[-1], r)
                if m and abs(m[0]) < 12:
                    quieta += 1
                    if quieta == 2:  # llegó al otro tope; una sola vez puede ser que no haya hecho caso
                        break
                    s.pulso(.45 * ancho)
                    continue
                quieta = 0
                if m and m[0] < 0:
                    pasos.append(-m[0])
                    xs.append(xs[-1] - m[0])
                else:  # no se reconoce (una pared lisa): lo que viene girando cada vez
                    xs.append(xs[-1] + (sorted(pasos)[len(pasos) // 2] if pasos else .45 * ancho))
            else:
                xs.append(0.0)
            fotos.append(f), refs.append(r)
            s.decir(f"Sacando la imagen del entorno: foto {len(fotos)}.")
            s.pulso(.45 * ancho)
        return fotos, xs, refs

    def bajar(s, cuanto):
        """Baja esa cantidad de puntos midiendo con la imagen. Devuelve cuánto bajó: si llegó al tope, menos."""
        bajo, antes = 0, rasgos(s.foto())
        while bajo < cuanto - 60:
            s.pulso(0, -min(cuanto - bajo, .4 * s.c["alto"]))
            ahora = rasgos(s.foto())
            m = s.correr(antes, ahora)
            paso = -m[1] if m else min(cuanto - bajo, .4 * s.c["alto"])
            if paso < 12:
                break
            bajo, antes = bajo + paso, ahora
        return bajo

    def panorama(s):
        """Imagen del entorno que pide el usuario: sobre ella se marcan las áreas y las demás se acomodan a sus medidas."""
        s.decir("Midiendo cómo se mueve la cámara.")
        s.medir()
        s.decir("Sacando la imagen del entorno: buscando el principio.")
        filas = s.barrer()
        ancho, alto = s.c["ancho"], s.c["alto"]
        if not filas:
            s.cargar()
            return s.decir("No se pudo sacar la imagen del entorno: la cámara no se movió o no manda video.")
        s.decir("Uniendo las fotos en una sola imagen.")
        pasos = sorted(b - a for _, _, xs, _ in filas for a, b in zip(xs, xs[1:]))
        cual = [n for n, (_, fs, _, _) in enumerate(filas) for _ in fs]
        fotos, refs = [x for _, fs, _, _ in filas for x in fs], [r for *_, rs in filas for r in rs]
        paso, ultima, alturas = pasos[len(pasos) // 2], sorted(xs[-1] for _, _, xs, _ in filas)[len(filas) // 2], [y for y, *_ in filas]
        ajuste = lambda f, k1, k2, confianza, giro: panorama.ajustar(
            refs, cual, (ancho, alto), dict(f=f, k1=k1, k2=k2, paso=paso / f, fin=giro, tilt=[ARRIBA + y / f for y in alturas]), lente=confianza)
        if s.c["lente"]:
            sol = ajuste(*s.c["lente"], s.c.get("giro", panorama.GIRO))
        else:  # modelo nuevo: prueba varios lentes y se queda con el que mejor hace coincidir las fotos
            sol = panorama.descubrir(ajuste, ancho, ultima)
            if sol["error"] and sol["error"] < 4:
                camaras.aprender(s.c["modelo"], {"lente": [round(sol["f"]), round(sol["k1"], 3), round(sol["k2"], 3), 30], "giro": round(sol["fin"], 2)})
        f, arriba = sol["f"], min(sol["tilt"])
        lugares = s.lugares_de(sol, cual, arriba)
        pano = {"largo": int(sol["fin"] * f + ancho), "altura": int((max(sol["tilt"]) - arriba) * f + alto), "filas": sorted({(y, k) for _, y, k in lugares}),
                "fija": s.relacionar(lugares, refs), "lente": {k: sol[k] for k in ("f", "k1", "k2", "paso", "fin", "tilt", "error")}}
        for m in MOMENTOS:  # las de cada hora eran con las medidas de la imagen anterior
            shutil.rmtree(f"{s.dir}/{m}", ignore_errors=True)
        escribir_json(s.dir + "/cambios.json", {})
        s.guardar_fotos(s.dir, fotos, lugares, sol, pano)
        s.pano, s.juegos, s.version, s.guardadas, s.sospechas = leer_json(s.dir + "/panorama.json"), {"base": (lugares, refs)}, None, [], 0
        escribir_json(s.dir + "/ruta.json", {})
        s.decir("Imagen del entorno lista.")

    def barrer(s):
        """Da una vuelta por cada altura, de arriba hacia abajo: [(y, fotos, xs, rasgos)]."""
        s.al_tope("y")
        filas, y, alto = [], 0, s.c["alto"]
        while len(filas) < 6:
            fotos, xs, refs = s.fila()
            if len(fotos) < 3:
                break
            filas.append((y, fotos, xs, refs))
            # baja donde haya de dónde agarrarse, para medir bien cuánto bajó
            s.pano, s.juegos = {"largo": int(xs[-1] + s.c["ancho"])}, {"base": ([[x, y, 1] for x in xs], refs)}
            s.pos = [xs[-1], y]
            s.mover_a((xs[max(range(len(refs)), key=lambda i: sum(p.pt[1] > .4 * alto for p in refs[i][0]))], y))
            s.pos[1] = y
            bajo = s.bajar(.6 * alto)
            if bajo < .2 * alto or ARRIBA + (y + bajo) / (s.c["lente"] or [.85 * s.c["ancho"]])[0] > 1.1:  # más abajo ya mira su propio pie
                break
            y = round(y + bajo)
        return filas

    def relacionar(s, lugares, refs):
        """A qué lugar del entorno corresponde cada punto de la cámara fija: (a, b, c, d), con x = a * x + b, y = c * y + d. O None."""
        import numpy as np
        if not s.c.get("fija"):
            return None
        quieta = rasgos(s.foto(camara=s.c["fija"]))
        w = s.c["ancho"]
        p = np.array([(*a, x + w / 2 + (b[0] - w / 2) * k, y + b[1]) for (x, y, k), r in zip(lugares, refs) for a, b in pares(quieta, r)])
        if len(p) < 20:
            return None
        for _ in range(4):  # dos rectas, sacando los pares que no cierran
            rx, ry = np.polyfit(p[:, 0], p[:, 2], 1), np.polyfit(p[:, 1], p[:, 3], 1)
            e = np.hypot(np.polyval(rx, p[:, 0]) - p[:, 2], np.polyval(ry, p[:, 1]) - p[:, 3])
            p = p[e <= max(np.median(e) * 2, 30)]
        return [float(v) for v in (*rx, *ry)] if .3 < rx[0] < 3 and .3 < ry[0] < 3 else None

    def rica(s, y, momento):
        """El lugar de esa altura con más de dónde agarrarse."""
        lugares, refs = s.juegos.get(momento) or s.juegos["base"]
        if not any(abs(l[1] - y) < 60 for l in lugares):
            lugares, refs = s.juegos["base"]
        return max(((len(r[0]), l) for l, r in zip(lugares, refs) if abs(l[1] - y) < 60), default=(0, [0, y]))[1][:2]

    def nivelar(s):
        """Si alguien la subió o bajó mucho a mano, la busca en altura."""
        alto = s.c["alto"]
        for py in (.4, .4, -1.2, -.4):
            s.pulso(0, py * alto)
            u = s.ubicar()
            if u:
                s.pos = list(u)
                return
        s.pulso(0, .8 * alto)

    def vuelta_control(s, momento):
        """Repite la vuelta en todas las alturas de la imagen del entorno: (fotos, lugares, rasgos, ajuste) o None."""
        fotos, refs, cual, tilts, pasos, giro = [], [], [], [], [], s.pano["largo"] - s.c["ancho"]
        lente, arriba = s.pano["lente"], min(s.pano["lente"]["tilt"])
        for n, (y, _) in enumerate(s.pano["filas"]):
            if not s.mover_a(s.rica(y, momento)) and momento in s.juegos and not fotos:
                s.nivelar()
                s.mover_a(s.rica(y, momento))
            y = s.pos[1]
            f = s.fila(cuidar=True)
            if not f or len(f[0]) < 3:
                return None
            fotos += f[0]
            refs += f[2]
            pasos += [b - a for a, b in zip(f[1], f[1][1:])]
            cual += [n] * len(f[0])
            tilts.append(y / lente["f"] + arriba)
            s.pos = [giro, y]
        sol = panorama.ajustar(refs, cual, (s.c["ancho"], s.c["alto"]), {**lente, "tilt": tilts, "paso": sorted(pasos)[len(pasos) // 2] / lente["f"]}, firme=30)
        return fotos, s.lugares_de(sol, cual, arriba), refs, sol

    def revisar(s, momento):
        """Saca la imagen de esta hora y la compara con la anterior de la misma hora."""
        import cv2, numpy as np
        titulo, d = MOMENTOS[momento].lower(), f"{s.dir}/{momento}"
        s.decir(f"Sacando la imagen de control ({titulo}).")
        vuelta = s.vuelta_control(momento)
        if not vuelta:
            return s.decir(f"No terminé la imagen de control ({titulo}). Pruebo de nuevo en unos minutos.")
        color, lugares, refs, sol = vuelta
        grises = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in color]
        antes, partes, guardar = s.leer_fotos(momento), [], True
        que, mapa = entorno.comparar(antes, (grises, lugares, refs), s.pano["largo"], s.pano["altura"]) if antes else ("nuevo", None)
        if que == "nuevo":
            texto = "Primera imagen. Desde mañana se compara."
        else:
            if que == "movida":
                s.sospechas += 1
                if s.sospechas < 2:
                    return s.decir("No reconozco el lugar. Lo confirmo con otra vuelta en unos minutos.")
                texto, guardar = "No reconoce el lugar: parece que movieron la cámara.", False
            elif que == "oscuro":
                texto, guardar = "No se pudo comparar: se ve muy poco.", False
            else:
                s.sospechas = 0
                viejo = np.load(d + "/mapa.npz") if os.path.exists(d + "/mapa.npz") else {"media": None, "veces": 0}
                media, veces = viejo["media"], int(viejo["veces"])
                media = media if media is not None and media.shape == mapa.shape else None
                partes = entorno.cambios(mapa, media, veces) if media is not None else []
                texto = contar(partes, leer_json(s.dir + "/areas.json", []), veces)
                media, veces = entorno.aprender(mapa, media, veces)
                np.savez(d + "/mapa.npz", media=media, veces=veces)
        if guardar:
            s.guardar_fotos(d, color, lugares, sol, s.pano)
            s.juegos[momento] = (lugares, refs)
        c = s.cambios()
        antes_movida = c.get("movida", False)
        c[momento] = {"hora": time.time(), "texto": texto, "partes": partes}
        c["movida"] = s.sospechas >= 2 or (antes_movida and not guardar)
        escribir_json(s.dir + "/cambios.json", c)
        s.decir(f"Imagen de control ({titulo}): {texto}")
        if c["movida"] and not antes_movida:
            import avisos
            conf = avisos.leer()
            if conf["activo"]:
                avisos.mandar(conf, "Cámara movida", f"{s.c['titulo']}: no reconoce el lugar. Si la moviste, sacá una imagen nueva en Cámaras que giran y revisá adónde apunta.")

    def vigilar(s):
        s.cargar()
        s.mirando(None)
        caida = False
        while True:
            time.sleep(1)
            try:
                s.paso()
                caida = False
            except Exception as x:
                print(time.strftime("%H:%M:%S"), s.nombre, type(x).__name__, x, flush=True)
                if not caida and isinstance(x, OSError):
                    s.decir("La cámara no responde. Fijate que esté enchufada y con red. Reintento solo.")
                caida = True
                time.sleep(15)


def contar(partes, areas, veces):
    """El resultado de comparar, en palabras."""
    if veces < 2:
        return "Está en su lugar. Todavía aprende qué cambios son normales."
    if not partes:
        return "Está en su lugar y no cambió nada importante."
    donde = []
    for a, b, c, d in partes[:5]:
        nombres = [x["nombre"] for x in areas if x["desde"] < b and a < x["hasta"] and x.get("arriba", 0) < d and c < x.get("abajo", 1)]
        altura = "arriba" if c + d < .66 else "al medio" if c + d < 1.34 else "abajo"
        donde.append(f"de {round(a * 100)} a {min(round(b * 100), 100)}, {altura}" + (f" ({', '.join(nombres)})" if nombres else ""))
    return "Está en su lugar, pero cambió algo: " + "; ".join(donde) + (" y otras partes." if len(partes) > 5 else ".")


def encendida():
    """True: recorren. "quietas": giran solo para seguir a alguien y sacar las imágenes del día. False: no giran solas."""
    with open(DATOS + "/avisos.json", encoding="utf-8") as f:
        return json.load(f).get("ronda", True)


def escuchar():
    """Le pregunta al motor cada segundo qué ve ahora."""
    falla = False
    while True:
        try:
            with urlopen(MOTOR + "/api/actividad", timeout=8) as r:
                actividad.update(json.load(r))
            falla = False
        except (OSError, ValueError) as x:
            actividad.clear()
            if not falla:
                print("sin conexión con el motor:", x, flush=True)
            falla = True
        time.sleep(1)


def probar():
    modelos = camaras.modelos()
    CAMARAS.update({n: {**camaras.GENERAL, **modelos[m], "titulo": n, "modelo": m, "url": ""} for n, m in (("camara1", "JA-A12"), ("camara2", "XM535_X6E-WEQ_8M"))})
    assert velocidad([(.1, 35), (.4, 105), (.8, 197), (1.3, 297), (1.8, 391)])== (209.3, -.099) and velocidad([(.1, 5), (.25, 9), (.5, 200)]) is None
    for total in (1, 2, 5, 8):
        esperas, i, pasos, peor = [0] * total, -1, [], 0
        for _ in range(3000):
            n = siguiente(esperas, i, random.Random(len(pasos)))
            assert n != i or total == 1
            i, esperas = n, [0 if k == n else e + 1 for k, e in enumerate(esperas)]
            pasos.append(n)
            peor = max(peor, *esperas)
        assert set(pasos) == set(range(total)) and peor <= 4 * total, (total, peor)
        if total > 2:  # después de cada parada puede venir cualquier otra
            assert len(set(zip(pasos, pasos[1:]))) == total * (total - 1)
    s = Camara("camara1")
    horas = {s.sorteo("noche", d, 1000) - d for d in range(50)}
    assert len(horas) == 50 and 0 <= min(horas) and max(horas) <= 800 and s.sorteo("noche", 49, 1000) == s.sorteo("noche", 49, 1000)
    c, f = CAMARAS["camara2"], {}
    assert elegir([(100, 0, 500, 400), (100, 300, 200, 500)], c) == (300 / 1152, 200 / 648) and elegir([], c) is None
    o = lambda id, quieta=False, tipo="person": [{"id": id, "label": tipo, "stationary": quieta}]
    assert retienen(o("a"), f, 0) and retienen(o("a", tipo="person-verified"), f, 0) and not retienen(o("a", tipo="car"), f, 0)
    assert retienen(o("d", True), f, 0) and not retienen(o("d", True), f, FIJA + 1)
    assert retienen(o("d"), f, FIJA + 2) and not f
    assert trabada((90, 0), (95, 0), 1800, 7000) == 7000 and trabada((7000, 0), (6990, 0), -900, 7000) == 0
    assert trabada((90, 0), (900, 0), 1800, 7000) is None and trabada((90, 0), (95, 0), 100, 7000) is None and trabada(None, (9, 0), None, 7000) is None
    assert "aprende" in contar([], [], 1) and "no cambió" in contar([], [], 2)
    patio = [{"nombre": "Patio", "desde": .39, "hasta": .85, "arriba": 0, "abajo": .5}]
    assert contar([(.4, .47, .1, .2), (.5, .6, .8, .9), (.9, 1.004, .5, .6)], patio, 3).endswith("cambió algo: de 40 a 47, arriba (Patio); de 50 a 60, abajo; de 90 a 100, al medio.")
    CAMARAS["camara1"]["vel"] = 1000
    s = Camara("camara1")  # seguimiento, sin mover nada
    s.pano, s.areas, hizo = {"largo": 7000, "altura": 2000, "filas": [[0, 1], [1280, 2]]}, [(1000, 5000, 0, 1500)], []
    s.pulso = lambda px, py=0: hizo.append((round(px), round(py)))
    s.pos = [2000, 0]
    s.seguir(.9, .5), s.seguir(.5, .9), s.seguir(.5, .1), s.seguir(.55, .6)
    assert hizo == [(512, 0), (0, -288)], hizo  # hacia arriba no puede: ya está en el tope
    s.pos = [6000, 0]
    s.seguir(.9, .5)
    assert len(hizo) == 2 and s.escala(640) == 1.5  # fuera de las áreas no la sigue
    dos = [(56, .9, (0, 0, 10, 10)), (56, .5, (1, 1, 10, 10)), (60, .5, (1, 1, 10, 10)), (56, .6, (50, 0, 60, 10))]
    assert len(NOMBRES) == 80 and NOMBRES[56] == "silla" and juntar(dos) == [dos[0], dos[3], dos[2]]
    s.c, s.paradas, s.guardadas, s.pos, hecho = {**s.c, "puntos": True}, [[1000, 0]], [0], [1000, 0], []
    s.aquietar = s.anotar_ruta = s.decir = lambda *_: None
    s.ubicar = lambda: (1000 if hecho.count("mover") else 1360, 0)
    s.mover_a = lambda d: hecho.append("mover") or True
    s.pedir, s.vistas, s.mirando = lambda op, cuerpo="": hecho.append(op) or "PresetToken>1<", [[.1, .2, 0, .5]], lambda v: visto.append(v)
    visto = []
    s.ir(0), s.ir(0)
    assert visto == [[.1, .2, 0, .5]] * 2
    assert hecho == ["GotoPreset", "mover", "SetPreset", "GotoPreset"] and s.guardadas == [0], hecho  # posición corrida: la corrige una vez
    s = Camara("camara1")  # quieta: el lugar elegido es su única parada, y puede seguir a alguien por todos lados
    s.pano, s.c = {"largo": 7000, "altura": 2000, "filas": [[0, 1], [1280, 2]]}, {**s.c, "ancho": 1280, "alto": 720}
    assert s.lugar({"x": .5, "y": .5}) == [2860, 640] and s.lugar({"x": 0, "y": 1}) == [0, 1280] and s.lugar(None) == s.lugar({"x": .5, "y": .5})
    s.paradas, s.vistas, idas, visto = [[1000, 0]], [[0, 0, 0, 0]], [], []
    s.decir, s.mirando, s.ir = lambda *_: None, visto.append, idas.append
    s.ubicar = lambda: (1040, 10)
    s.confirmar()
    assert visto == [[0, 0, 0, 0]] and not idas  # bien apuntada: no se mueve
    s.ubicar = lambda: (1400, 10)
    s.confirmar()
    s.ubicar = lambda: None
    s.confirmar()
    assert idas == [0] and siguiente([0], 0) == 0
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
    else:
        import cv2
        cv2.setNumThreads(4)  # que ubicarse no le saque procesador a la detección
        threading.Thread(target=escuchar, daemon=True).start()
        threading.Thread(target=opinion.vigilar, args=(escribir_json, actividad), daemon=True).start()
        threading.Thread(target=ThreadingHTTPServer(("", 8080), Pregunta).serve_forever, daemon=True).start()
        hilos = [threading.Thread(target=Camara(n).vigilar) for n, c in CAMARAS.items() if c["ruta"]]
        [h.start() for h in hilos]
        [h.join() for h in hilos]  # si el programa principal termina, Python no deja repartir trabajo entre hilos
