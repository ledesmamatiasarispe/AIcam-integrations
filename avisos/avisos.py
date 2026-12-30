"""La web: pide el ingreso, muestra las páginas y avisa al teléfono (ntfy) si hay una persona fuera de horario.
Uso: avisos.py | avisos.py probar
Lo que se ve y se graba lo sabe el motor; acá se le pregunta y se reparte solo a quien ingresó."""
import functools, gzip, hashlib, html, json, os, re, secrets, socket, sys, threading, time, zipfile
from datetime import datetime
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import aprender, buscar, camaras, ensenar, ingreso, navegador, oido, opinion, paginas, pisos, presencia, ronda
from marco import acceso, cartel, llave, manda, marco, opciones

MOTOR = paginas.MOTOR
NTFY = os.environ.get("NTFY_URL", "https://ntfy.sh")
DIRECCION = os.environ.get("DIRECCION", "").rstrip("/")  # la de esta página, para los avisos de ntfy
ARCHIVO = os.environ.get("AVISOS_ARCHIVO", "/datos/avisos.json")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
NUMEROS = {  # nombre: (texto, mínimo, máximo)
    "segundos": ("Segundos que tiene que quedarse la persona antes de avisar", 0, 600),
    "seguridad": ("Seguridad mínima de que es una persona, en porcentaje", 50, 99),
    "pausa": ("Minutos de espera entre un aviso y otro de la misma cámara", 0, 240),
}
GRABACION = {  # nombre: (texto, mínimo, máximo)
    "todo": ("Días que se guarda todo el video", 0, 60),
    "movimiento": ("Días que se guarda el video con movimiento", 0, 90),
    "personas": ("Días que se guardan las personas, los animales y los vehículos detectados", 1, 365),
}
SENSIBILIDAD = {10: "Alta: detecta cambios chicos", 30: "Media", 50: "Baja: solo cambios grandes"}
ESTATICOS = {f"/avisos/{n}": "text/css" if n.endswith("css") else "text/javascript" for n in ("estilo.css", "comun.js", "camaras.js", "camara.js", "video.js", "mensaje.js", "navegador.js", "movimiento.js", "linea.js", "ia.js", "caras.js", "rondas.js", "areas.js", "zonas.js")} | {
    "/trabajador.js": "text/javascript", "/avisos/letra.woff2": "font/woff2", "/avisos/icono.svg": "image/svg+xml", "/avisos/app.json": "application/manifest+json"}
FIJO = re.compile(r"""(?<=["(])(/avisos/[a-z]+\.(?:js|css|svg|woff2)|/video-rtc\.js)(?=[")])""")  # cada archivo fijo que se nombra en una página, en un estilo o en otro archivo
APP = re.compile(r"/app/(version\.json|AIcam(?:-\d+)?\.apk)", re.ASCII)  # la aplicación de Android: la pone android/publicar.sh en /datos/app
# Todo lo que puede quien tiene permiso «mirar». Lo que no está acá se le niega: una ruta nueva queda cerrada hasta que alguien la agregue.
MIRAR = {"GET": {"/", "/camara", "/historial", "/historial/ver", "/buscar", "/grabaciones", "/guardados", "/casos", "/casos/ver", "/casos/bajar", "/estadisticas", "/movimiento", "/lugares", "/lugares/ver", "/cuenta", "/avisos/navegador", "/avisos/presencia/telefono", "/avisos/nuevos", "/datos", "/clip", "/video-rtc.js", "/api/ws"},
         "POST": {"/cuenta", "/avisos/navegador"}}
MIRAR_MOTOR = re.compile(r"/api/(?:[\w-]+/latest\.jpg|events/[\d.]+-[0-9a-f]+/(?:thumbnail|snapshot)\.jpg|cambio/[\w-]+)", re.ASCII)  # solo GET; sin % ni barras de más, así el motor entiende lo mismo que acá
AJUSTES = "/datos/ajustes.json"  # lo lee el motor
CAIDAS, CAIDA, VUELTA = "/datos/caidas.json", 300, 120  # cómo está cada cámara; segundos seguidos sin grabar, y grabando de nuevo, para avisar
TELEFONOS = "/datos/telefonos.json"  # {cámara: si alguien lo dejó prendido}: apagarlo a propósito no es una caída
SIN_CAIDAS = {"camara4"}  # la del laboratorio: el dueño pidió que no avise nada
INICIAL = {
    "activo": True, "segundos": 3, "seguridad": 70, "pausa": 10,
    "dias": [{"abierto": d < 6, "desde": "07:00", "hasta": "13:00" if d == 5 else "18:00"} for d in range(7)],
}
DE_DATOS = ("/avisos/perfil/copia", "/datos", "/clip", "/video-rtc.js", "/avisos/rondas/datos", "/avisos/rondas/imagen", "/avisos/ia/objetos", "/avisos/zonas/datos", "/avisos/nuevos")  # contestan datos y no una página
ESPERA, escuchando = 55, [0]  # segundos que la aplicación queda esperando un aviso en cada pedido; y la última vez que había alguna esperando
INSISTE = 15  # cuántas veces se manda un aviso que nadie confirma
candado = threading.Lock()
estado = {"motor": None, "aviso": None, "error": ""}


def leer():
    with open(ARCHIVO, encoding="utf-8") as f:
        return json.load(f)


def guardar(c):
    with candado:
        with open(ARCHIVO + ".tmp", "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False, indent=1)
        os.replace(ARCHIVO + ".tmp", ARCHIVO)


def modo(c, ahora):
    return c.get("modo", "horario") if ahora < c.get("modo_hasta", float("inf")) else "horario"


def para(c, cam):
    """La configuración como vale en esa cámara: las que no son de la casa siguen siempre los horarios, sin importar el modo."""
    return {**c, "modo": "horario"} if cam.removesuffix("_fija") in c.get("aparte", ()) else c


def en_horario(c, t):
    """True si a esa hora es normal que haya gente. El modo elegido en la portada pesa más que los horarios. Un horario puede cruzar la medianoche (22:00 a 06:00)."""
    if modo(c, t.timestamp()) != "horario":
        return modo(c, t.timestamp()) == "casa"
    hora, hoy, ayer = t.strftime("%H:%M"), c["dias"][t.weekday()], c["dias"][(t.weekday() - 1) % 7]
    if hoy["abierto"]:
        if hoy["desde"] < hoy["hasta"]:
            if hoy["desde"] <= hora < hoy["hasta"]:
                return True
        elif hora >= hoy["desde"]:
            return True
    return ayer["abierto"] and ayer["desde"] >= ayer["hasta"] and hora < ayer["hasta"]


def avisa(e):
    return ronda.CAMARAS.get(e["camera"].removesuffix("_fija"), {}).get("avisa", True)


def merece_aviso(c, e, ahora):
    fin = e.get("end_time") or ahora
    # por las zonas; si todavía no se sabe dónde está, espera un poco y ante la duda avisa
    donde = e.get("avisa", True)
    if donde is False or donde is None and not e.get("end_time") and ahora - e["start_time"] < 15:
        return False
    return (c["activo"] and avisa(e) and not en_horario(para(c, e["camera"]), datetime.fromtimestamp(fin))
            and fin - e["start_time"] >= c["segundos"]
            and ((e.get("data") or {}).get("top_score") or 0) * 100 >= c["seguridad"])


def por_lugares(c, e, opiniones, piso, ahora):
    """[(título, nivel, lugar)] de los avisos que tocan por los lugares pintados donde estuvo; vacío si ninguno. El nivel es el del lugar, por su orden en pisos.NIVELES. De personas, solo si la segunda mirada confirmó que lo es; sin confirmar, valen los avisos de siempre.
    Cada lugar dice qué hace con «Estoy en casa» y con «Me voy»: avisar, nada, o lo mismo que según los horarios. Quedarse mucho avisa a cualquier hora, también en los públicos."""
    if not (e.get("zonas") and c["activo"] and avisa(e) and not e.get("descartada")):
        return []
    estuvo, tiempo, nivel = e.get("estuvo") or {}, lambda s: pisos.DEMORAS[s].lower(), lambda p: [*pisos.NIVELES].index(p["nivel"])
    t = datetime.fromtimestamp(e.get("end_time") or ahora)  # shortcut: si se queda hasta que se vence el horario de un lugar que ya dejó, avisa igual
    ahi = modo(para(c, e["camera"]), t.timestamp())
    hace = lambda p: "igual" if ahi == "horario" else p[ahi]
    lugares = [p for p in piso["lugares"] if hace(p) != "no"]
    if e["label"] != "person":
        return [(f"{'Moto detenida' if e['label'] == 'motorcycle' else 'Auto detenido'} más de {tiempo(p['autos'])} en {p['nombre']}", nivel(p), p["nombre"]) for p in lugares if p["autos"] and estuvo.get(p["nombre"], 0) >= p["autos"]]
    if not opiniones.get(e["id"], {}).get("persona"):
        return []
    dias = lambda p: [{"abierto": d, "desde": p["desde"], "hasta": p["hasta"]} for d in p["dias"]]
    espera = e.get("sub_label") or not e.get("end_time") and ahora - e["start_time"] < 10  # a la cara hay que darle un rato para que se reconozca
    van = [p for p in lugares if p["nombre"] in e["zonas"] and not (p["conocidos"] and espera)]
    sin = [p for p in van if hace(p) == "avisar" or p["regla"] == "nunca" or p["regla"] == "horario" and not en_horario({"dias": dias(p)}, t)]
    return [(f"Persona en {p['nombre']}", nivel(p), p["nombre"]) for p in sin] + [(f"Alguien se quedó más de {tiempo(p['demora'])} en {p['nombre']}", nivel(p), p["nombre"]) for p in van if p not in sin and p["demora"] and estuvo.get(p["nombre"], 0) >= p["demora"]]


def mandar(c, titulo, texto, ir="/", nivel="fuerte"):
    """A la aplicación AIcam, que lo busca en «mandados», por ntfy y a los navegadores anotados. nivel: uno de pisos.NIVELES. Falla solo si no llegó por ninguno."""
    # tocar el aviso abre la detección; esa página igual pide el ingreso
    cuerpo, falla = json.dumps({"topic": c["canal"], "title": titulo, "message": texto, "priority": {"silencioso": 2, "normal": 3}.get(nivel, 5), **({"click": DIRECCION + ir} if DIRECCION else {})}).encode(), None
    def anotar():
        aprender.intentar("INSERT INTO mandados(hora, titulo, texto, ir, nivel) VALUES(?,?,?,?,?)", time.time(), titulo, texto, ir, nivel)
        aprender.intentar("DELETE FROM mandados WHERE hora < ?", time.time() - 7 * 86400)
    if oye := time.time() - escuchando[0] < 5:  # primero: ntfy puede tardar
        anotar()
    try:
        urlopen(Request(NTFY, cuerpo, {"Content-Type": "application/json"}), timeout=15).close()
    except OSError as x:
        falla = x
    if not navegador.mandar(titulo, texto, ir, nivel=nivel) and falla and not oye:
        raise falla
    if not oye:
        anotar()


def ver_en(e):
    return "/historial/ver?" + urlencode({"id": e["id"]})


def quien(e):
    """Texto del aviso: el nombre si se reconoció la cara. No reconocerla no prueba que sea un extraño."""
    n = e.get("sub_label")
    n = n[0] if isinstance(n, list) else n
    return f"Parece {n.replace('_', ' ')}" if n else "Persona sin reconocer"


def titulo_de(cam):
    return ronda.CAMARAS.get(cam, {}).get("titulo", cam)


def sonidos_que_avisan(c, eventos, avisados, ultimo, ahora):
    """Los sonidos que hay que avisar: elegidos en la página, fuera de horario y sin repetir."""
    return [e for e in eventos if e["label"] in c.get("sonidos", []) and e["id"] not in avisados and c["activo"] and avisa(e) and not en_horario(para(c, e["camera"]), datetime.fromtimestamp(e["start_time"]))
            and not e.get("descartada") and ((e.get("data") or {}).get("top_score") or 1) >= aprender.minimo_sonido(e["camera"], e["label"]) and ahora - ultimo.get((e["camera"], e["label"]), 0) >= c["pausa"] * 60]


def pedir_eventos(**filtro):
    with urlopen(f"{MOTOR}/api/events?" + urlencode({"labels": "person", "limit": 100, **filtro}), timeout=10) as r:
        return json.load(r)


def lapso(segundos):
    h, m = divmod(max(round(segundos / 60), 1), 60)
    return " y ".join(f"{n} {t}{'s' * (n != 1)}" for n, t in ((h, "hora"), (m, "minuto")) if n)


def seguir(d, anda, paso, ahora):
    """Anota cómo está una cámara, o el motor. visto: la última vez que anduvo antes de la caída, o 0 si nunca se la vio andar; mal y bien: segundos seguidos así, o None."""
    k, otro = ("bien", "mal") if anda else ("mal", "bien")
    if anda and d["bien"] is None:
        d["vuelta"] = ahora
    d[k], d[otro] = 0 if d[k] is None else d[k] + paso, None
    if anda and not d["avisada"]:
        d["visto"] = ahora


def por_avisar(todas, k, espera):
    """Las que hace rato que están así y falta avisar. Si a otra le falta menos de un minuto, la espera: van en un solo aviso."""
    van = {n: d for n, d in todas.items() if d["visto"] and d[k] is not None and d["avisada"] == (k == "bien")}
    return {} if any(espera - 60 <= d[k] < espera for d in van.values()) else {n: d for n, d in van.items() if d[k] >= espera}


def cuidar_camaras(s, c, todas, ahora):
    """Avisa si una cámara deja de grabar y cuando vuelve. s: lo anotado, que también se guarda en CAIDAS; todas: lo que dice el motor de cada una, o None si no contesta."""
    paso, s["hora"] = min(max(ahora - s.get("hora", ahora), 0), 30), ahora  # con tope: lo que pasó con este programa apagado no se vio
    nueva, aparatos, faltan = (lambda visto: {"visto": visto, "mal": None, "bien": None, "avisada": False}), s.setdefault("camaras", {}), s.setdefault("faltan", [])
    seguir(s.setdefault("motor", nueva(ahora)), todas is not None, paso, ahora)
    andan = {}
    for n, v in (todas or {}).items():
        n = n.removesuffix("_fija")  # los dos lentes son un solo aparato
        if v.get("apagada"):
            aparatos.pop(n, None)
        elif n not in SIN_CAIDAS:
            andan[n] = andan.get(n, True) and v["bien"] and v["graba"]
    for n, anda in andan.items():
        seguir(aparatos.setdefault(n, nueva(0)), anda, paso, ahora)
    cambio = False
    if c.get("caidas", True) and c["activo"] and modo(c, ahora) != "casa":  # si no, queda para cuando se pueda, si sigue caída
        desde = lambda ds: f"desde {datetime.fromtimestamp(t := min(d['visto'] for d in ds.values())):{'las %H:%M' if ahora - t < 43200 else 'el %d/%m a las %H:%M'}}"
        for ds, es_motor in (({"": s["motor"]}, True), ({n: aparatos[n] for n in andan}, False)):
            if mal := por_avisar(ds, "mal", CAIDA):
                faltan.append(["El sistema de cámaras no responde", f"No responde {desde(mal)}. Puede que no esté grabando."] if es_motor else
                              ["Cámara sin grabar" if len(mal) == 1 else "Cámaras sin grabar", f"{' y '.join(map(titulo_de, mal))} {'dejó' if len(mal) == 1 else 'dejaron'} de grabar {desde(mal)}. Puede ser la luz, la red o la cámara."])
            if bien := por_avisar(ds, "bien", VUELTA):
                faltan.append(["El sistema de cámaras volvió", f"Estuvo sin responder {lapso(s['motor']['vuelta'] - s['motor']['visto'])}."] if es_motor else
                              ["Volvió a grabar", " ".join(f"{titulo_de(n)} volvió; estuvo sin grabar {lapso(d['vuelta'] - d['visto'])}." for n, d in bien.items())])
            for d in mal.values():
                d["avisada"] = True
            for d in bien.values():
                d.update(avisada=False, visto=ahora)
        cambio, faltan[:] = bool(faltan), faltan[-10:]
    try:
        while cambio and faltan:  # si falla queda anotado, y se reintenta en la próxima vuelta
            mandar(c, *faltan[0])
            faltan.pop(0)
            estado["aviso"] = ahora
    finally:
        if cambio or not 0 <= ahora - s.get("guardado", 0) < 60:
            s["guardado"] = ahora
            ronda.escribir_json(CAIDAS, s)


def modo_solo(c, eventos, ahora):
    """Modo casa automático: anota las caras que se ven y cambia el modo si corresponde. Devuelve la configuración que queda."""
    for e in eventos:
        n = e.get("sub_label")
        if n and e["label"] == "person" and not e.get("descartada") and e["camera"].removesuffix("_fija") not in c.get("aparte", ()):
            n = n[0] if isinstance(n, list) else n
            presencia.vistas[n] = max(presencia.vistas.get(n, 0), e.get("end_time") or ahora)
    presencia.olvidar(ingreso.leer("sesiones"))
    va = presencia.decidir(c, presencia.leer(), ahora)
    if not va:
        return c
    antes, c = modo(c, ahora), con_modo(leer(), va[0], ahora)
    guardar(c)
    if antes != va[0]:
        titulo, texto = {"casa": ("Modo: Estoy en casa", f"Llegó {va[1].replace('_', ' ')}: el teléfono está cerca y una cámara le reconoció la cara. Las cámaras de la casa no avisan, salvo en los lugares del piso que elegiste. Si no es así, cambialo en Cámaras."),
                         "afuera": ("Modo: Me voy", "No queda ningún teléfono cerca de la casa. Desde ahora avisa a cualquier hora."), "horario": ("Modo: Según los horarios", "No queda ningún teléfono cerca de la casa.")}[va[0]]
        try:
            mandar(c, titulo, texto, "/", "normal")
        except OSError as x:
            print("modo:", x, file=sys.stderr, flush=True)
    return c


def con_modo(c, cual, ahora, a_mano=False):
    """En casa se vence: olvidarlo puesto dejaría la casa sin avisos."""
    c = {k: v for k, v in c.items() if k != "modo_hasta" and not (a_mano and k == "modo_manual")}
    return {**c, "modo": cual, "modo_desde": ahora, **({"modo_hasta": ahora + 12 * 3600} if cual == "casa" else {"modo_manual": ahora} if a_mano else {})}


def vigilar():
    aprender.intentar("DELETE FROM sin_confirmar WHERE desde < ?", time.time() - 86400)  # y crea la tabla si falta
    avisados, ultimo = {i: time.time() for i, in aprender.hacer("SELECT id FROM avisados")}, {}  # id del evento -> hora; cámara -> hora del último aviso
    try:
        caidas = ronda.leer_json(CAIDAS, {})
    except (OSError, ValueError):  # se cortó la luz mientras se escribía
        caidas = {}
    caidas.setdefault("al_dia", time.time())  # hasta cuándo se avisó todo lo que correspondía
    while True:
        try:
            ahora, c = time.time(), leer()
            corte = ahora - caidas["al_dia"] > 120
            desde = max(min(ahora, caidas["al_dia"]) - 120, ahora - 86400)
            eventos = {e["id"]: e for e in pedir_eventos(in_progress=1) + pedir_eventos(after=desde, limit=500)}
            estado["motor"], opiniones = ahora, ronda.leer_json(opinion.ARCHIVO, {})
            c = modo_solo(c, eventos.values(), ahora)
            llegan = presencia.llegando(c, presencia.leer(), ahora) and modo(c, ahora) != "casa"
            if corte and (viejos := atrasados(c, eventos.values(), avisados, opiniones, desde + 120, ahora)):
                mandar(c, "Mientras no se podía avisar", contar_atrasados(viejos), ver_en(viejos[0]) if len(viejos) == 1 else "/historial")
                for e in viejos:
                    avisados[e["id"]] = avisados["piso", e["id"]] = estado["aviso"] = ahora
                    aprender.anotar_aviso(e["id"])
            autos = {}
            if any(p["autos"] for p in pisos.leer()["lugares"]):
                autos = {e["id"]: e for e in pedir_eventos(labels="car,motorcycle", in_progress=1) + pedir_eventos(labels="car,motorcycle", after=desde)}
            avisar_lugares_pintados(c, [*eventos.values(), *autos.values()], avisados, ultimo, opiniones, ahora)
            for e in eventos.values():
                cam = e["camera"].removesuffix("_fija")  # los dos lentes de un mismo aparato avisan una sola vez
                if e["id"] in avisados or ahora - ultimo.get(cam, 0) < c["pausa"] * 60 or not merece_aviso(c, e, ahora) or not opinion.avisar(e, opiniones, ahora):
                    continue
                if llegan and cam not in c.get("aparte", ()) and not e.get("end_time") and ahora - e["start_time"] < 15:  # puede ser quien llega: se le da un rato a la cara
                    continue
                hora = datetime.fromtimestamp(e["start_time"]).strftime("%H:%M")
                mandar(c, "Persona fuera de horario", f"{quien(e)}. {titulo_de(cam)}{": " + ", ".join(e["zonas"]) if e.get("zonas") else ""}. Apareció a las {hora}.", ver_en(e))
                avisados[e["id"]] = ultimo[cam] = estado["aviso"] = ahora
                aprender.anotar_aviso(e["id"])
            caidas["al_dia"] = ahora
            if c.get("sonidos"):
                oidos = {e["id"]: e for e in pedir_eventos(labels=",".join(c["sonidos"]), after=desde)}
                for e in sonidos_que_avisan(c, oidos.values(), avisados, ultimo, ahora):
                    mandar(c, "Sonido fuera de horario", f"Parece {oido.SONIDOS[e['label']][1]}. {titulo_de(e['camera'].removesuffix('_fija'))}, a las {datetime.fromtimestamp(e['start_time']):%H:%M}.", ver_en(e))
                    avisados[e["id"]] = ultimo[e["camera"], e["label"]] = estado["aviso"] = ahora
                    aprender.anotar_aviso(e["id"])
            avisar_lugares(c, avisados, ahora)
            if leer_buscados() and c["activo"]:
                buscar_y_avisar(c, avisados, ultimo, opiniones, ahora)
            insistir(c, ahora)
            avisados = {i: h for i, h in avisados.items() if ahora - h < 86400 or i in eventos or i in autos}
            estado["error"] = ""
        except Exception as x:  # sin red o el motor reiniciando: se reintenta, el aviso no se pierde
            estado["error"] = str(x)
            print("error:", x, file=sys.stderr, flush=True)
        try:
            todas = paginas.motor("estado", espera=8)["camaras"]
        except Exception:
            todas = None
        try:
            cuidar_camaras(caidas, leer(), todas, time.time())
        except Exception as x:
            estado["error"] = str(x)
            print("caídas:", x, file=sys.stderr, flush=True)
        time.sleep(5)


def hay_vehiculo(e):
    """Si la segunda mirada también ve un auto o una moto ahí. Si no está, o es muy chico para saberlo, se le cree al motor."""
    try:
        cree = opinion.en_la_foto(opinion.pedir(f"/events/{e['id']}/snapshot.jpg"), e["caja"], ("car", "motorcycle")) if e.get("caja") else None
    except HTTPError:  # ya no está la foto
        cree = None
    return cree is None or cree >= .2  # bajo: a una camioneta la segunda mirada la puede tomar por camión, y eso no lo cuenta


def avisar_lugares_pintados(c, eventos, avisados, ultimo, opiniones, ahora):
    """Aparte de los otros avisos: que ya haya salido uno por el horario general no tapa este."""
    piso = pisos.leer()
    while aprender.confirmados:
        i = aprender.confirmados.pop()
        for k in [k for k, h in ultimo.items() if isinstance(k, tuple) and len(k) == 3 and avisados.get((k[0], i, k[2])) == h]:  # solo si la pausa la empezó ese aviso
            del ultimo[k]
    for e in eventos:
        cam, persona = e["camera"].removesuffix("_fija"), e["label"] == "person"
        clave = "piso" if persona else "auto"  # aparte: un auto que llega no tiene que callar a quien se baja
        if e["id"] in avisados and not persona or ("piso", e["id"]) in avisados:
            continue
        # cada lugar tiene su propia pausa: el aviso de uno no calla el de otro
        dice = [x for x in por_lugares(c, e, opiniones, piso, ahora) if (clave, e["id"], x[2]) not in avisados and ahora - ultimo.get((clave, cam, x[2]), 0) >= c["pausa"] * 60]
        if not dice:
            continue
        niveles = [*pisos.NIVELES]
        n = max(k for _, k, _ in dice)
        if not persona and not hay_vehiculo(e):
            avisados[e["id"]] = ahora
            continue
        camino = f" Pasó por: {', después '.join(e['zonas'])}." if len(e["zonas"]) > 1 else ""
        titulo, texto = ". ".join(t for t, *_ in dice), f"{quien(e) + '. ' if persona else ''}{titulo_de(cam)}.{camino} Apareció a las {datetime.fromtimestamp(e['start_time']):%H:%M}."
        mandar(c, titulo, texto + " Abrí este aviso y confirmá que lo viste." * (niveles[n] == "confirmar"), ver_en(e), niveles[n])
        if niveles[n] == "confirmar":
            aprender.intentar("INSERT OR REPLACE INTO sin_confirmar VALUES(?,?,?,?,?,1)", e["id"], titulo, texto, ahora, ahora)
        voz = next((p["voz"] for p in piso["lugares"] for _, _, lugar in dice if p["nombre"] == lugar and p["voz"]), "") if persona else ""
        if voz and ronda.CAMARAS.get(cam, {}).get("habla"):
            threading.Thread(target=advertir, args=(cam, voz), daemon=True).start()  # aparte: espera a que termine de sonar
        for _, _, lugar in dice:
            avisados[clave, e["id"], lugar] = ultimo[clave, cam, lugar] = ahora
        estado["aviso"] = ahora  # shortcut: si se reinicia con la persona ahí, avisa de nuevo
        if persona and n >= niveles.index("fuerte"):  # los más suaves no reemplazan al del horario general
            avisados[e["id"]] = ultimo[cam] = ahora
        elif not persona:
            avisados[e["id"]] = ahora
        aprender.anotar_aviso(e["id"])


def advertir(cam, voz):
    """Pasa por el parlante de la cámara un mensaje ya grabado."""
    try:
        with open(f"{os.path.dirname(os.path.abspath(__file__))}/voz-{voz}.ogg", "rb") as f:
            paginas.motor("hablar/" + cam, "POST", f.read(), espera=60)
    except Exception as x:  # el aviso al teléfono ya salió
        print("advertir:", cam, type(x).__name__, x, file=sys.stderr, flush=True)


def insistir(c, ahora):
    """Repite cada minuto los avisos que piden confirmación. Para si alguien confirma, si se marca como falsa alarma, si se apagan los avisos o a las INSISTE veces."""
    for p in aprender.hacer("SELECT * FROM sin_confirmar WHERE veces < ? AND ultimo <= ?", INSISTE, ahora - 60) if c["activo"] else []:
        e = next(iter(pedir_eventos(id=p["id"], labels="all")), None)
        if not e or e.get("descartada"):
            aprender.hacer("DELETE FROM sin_confirmar WHERE id = ?", p["id"])
            continue
        mandar(c, f"Sin confirmar: {p['titulo']}", f"{p['texto']} Aviso {p['veces'] + 1} de {INSISTE}. Abrilo y confirmá que lo viste.", ver_en(p), "confirmar")
        aprender.hacer("UPDATE sin_confirmar SET ultimo = ?, veces = veces + 1 WHERE id = ?", ahora, p["id"])


def atrasados(c, eventos, avisados, opiniones, desde, ahora):
    """Las personas que se vieron mientras no se podía avisar (sin internet, o el motor sin contestar) y ya no están. Van juntas en un solo aviso."""
    piso = pisos.leer()
    return sorted((e for e in eventos if e.get("end_time") and desde - 15 < e["end_time"] < ahora - 120 and e["id"] not in avisados and (merece_aviso(c, e, ahora) and opinion.avisar(e, opiniones, ahora) or por_lugares(c, e, opiniones, piso, ahora))), key=lambda e: e["start_time"])


def contar_atrasados(es):
    lista = [f"{titulo_de(e['camera'].removesuffix('_fija'))} a las {datetime.fromtimestamp(e['start_time']):%H:%M}" for e in es]
    return ("Hubo una detección de persona: " if len(es) == 1 else f"Hubo {len(es)} detecciones de personas: ") + "; ".join(lista[:5]) + (f"; y {len(lista) - 5} más" if len(lista) > 5 else "") + "."


def leer_buscados():
    return ronda.leer_json(buscar.BUSCADOS, {})


def buscar_y_avisar(c, avisados, ultimo, opiniones, ahora):
    """Lo que se pidió en «Avisarme si aparece»: a cualquier hora, en cualquier modo."""
    from motor import OTROS
    buscados = leer_buscados()
    try:
        nuevas = [(i, e) for hora, i, e in buscar.preguntar("coincidencias", 5) if i in buscados and ahora - hora < 300 and (i, e) not in avisados and ahora - ultimo.get(i, 0) >= c["pausa"] * 60]
    except OSError as x:  # el buscador reiniciando no tiene que frenar los demás avisos
        return print("buscados:", x, file=sys.stderr, flush=True)
    for i, id in nuevas:
        e = next(iter(pedir_eventos(id=id, labels="all")), None)
        if not e or e["descartada"] or e["label"] in OTROS or not avisa(e) or ahora - ultimo.get(i, 0) < c["pausa"] * 60 or e["label"] == "person" and not opinion.avisar(e, opiniones, ahora):
            continue
        mandar(c, "Apareció algo que buscabas", f"Se parece a «{buscados[i]['texto']}». {titulo_de(e['camera'].removesuffix('_fija'))}, a las {datetime.fromtimestamp(e['start_time']):%H:%M}.", ver_en(e))
        avisados[i, id] = ultimo[i] = estado["aviso"] = ahora
        aprender.anotar_aviso(id)


def avisar_lugares(c, avisados, ahora):
    """Los cambios de estado de un lugar que pidieron aviso, a cualquier hora. Si no se pudo mandar, se reintenta durante 5 minutos."""
    for x in aprender.hacer("SELECT x.id, x.estado, x.hora, l.id AS lugar, l.nombre, l.camara, l.avisa FROM cambios x JOIN lugares l ON l.id = x.lugar WHERE NOT x.avisado ORDER BY x.id"):
        if ("cambio", x["id"]) not in avisados and ahora - x["hora"] < 300 and c["activo"] and x["avisa"] in ("*", x["estado"]) and avisa({"camera": x["camara"]}):
            mandar(c, f"{x['nombre']}: {x['estado']}", f"Parece que cambió a las {datetime.fromtimestamp(x['hora']):%H:%M}. {titulo_de(x['camara'].removesuffix('_fija'))}.", f"/lugares/ver?id={x['lugar']}")
            avisados["cambio", x["id"]] = estado["aviso"] = ahora
        aprender.hacer("UPDATE cambios SET avisado = 1 WHERE id = ?", x["id"])


def pagina_buscados(texto="", mensaje="", mal=False):
    lista = "".join(f"""<li class="fila"><span>{html.escape(b["texto"])}, {"solo si está muy seguro" if b["minimo"] == buscar.MINIMOS["seguro"] else "más sensible"}</span>
<form method="post"><input type="hidden" name="id" value="{html.escape(i)}"><button class="segundo" name="accion" value="quitar">Dejar de avisar<span class="oculto">: {html.escape(b["texto"])}</span></button></form></li>""" for i, b in leer_buscados().items())
    return marco("Avisarme si aparece", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<p class="ayuda">Escribí cómo es lo que buscás y llega un aviso al teléfono cuando una cámara vea algo así, a cualquier hora. Anda mejor con cosas que se notan, como «auto rojo» o «persona con casco». Es una ayuda: puede escaparse o equivocarse, y no reconoce a una persona en particular.</p>
<section class="tarjeta"><h2>Agregar</h2><form method="post"><div class="fila"><label for="texto">Qué buscar</label><input type="text" id="texto" name="texto" maxlength="100" required value="{html.escape(texto)}"></div>
<div class="fila"><label for="minimo">Cuándo avisar</label><select id="minimo" name="minimo"><option value="seguro">Solo si está muy seguro</option><option value="sensible">Más sensible, con más errores</option></select></div>
<button name="accion" value="agregar">Agregar</button></form></section>
<section class="tarjeta"><h2>Lo que se está buscando</h2>{f'<ul class="lista">{lista}</ul>' if lista else '<p class="vacio">Todavía nada.</p>'}</section>""", "/avisos/buscados")


def guardar_buscado(uno):
    """Agrega o quita. Devuelve lo que hay que contarle a la persona."""
    if uno("accion") == "quitar":
        with candado:
            ronda.escribir_json(buscar.BUSCADOS, {i: b for i, b in leer_buscados().items() if i != uno("id")})
        return "Listo, ya no avisa por eso."
    texto, minimo = " ".join(uno("texto").split())[:100], buscar.MINIMOS.get(uno("minimo"))
    if len(texto) < 3 or not minimo:
        raise ValueError("Escribí qué buscar, con al menos tres letras.")
    if len(leer_buscados()) >= 20:
        raise ValueError("Hay 20 búsquedas, que es el máximo. Quitá alguna.")
    try:
        antes = sum(p >= minimo for _, p in buscar.preguntar("buscar", texto=texto))
    except OSError:
        raise ValueError("El buscador se está iniciando. Probá de nuevo en un minuto.") from None
    with candado:
        ronda.escribir_json(buscar.BUSCADOS, {**leer_buscados(), secrets.token_hex(4): {"texto": texto, "minimo": minimo}})
    return f"Listo. Con lo que hay guardado, habría coincidido con {'100 detecciones o más: conviene ser más preciso' if antes >= 100 else f'{antes} detección' if antes == 1 else f'{antes} detecciones'}."


def leer_grabacion():
    from motor import AJUSTES as comunes
    return {**comunes, **ronda.leer_json(AJUSTES, {})}


def numero(f, k, texto, a, b):
    v = f.get(k, [""])[0]
    if not v.isdecimal() or not a <= int(v) <= b:
        raise ValueError(f"{texto}: tiene que ser un número entre {a} y {b}.")
    return int(v)


def ajustes_nuevos(f):
    """Lo que se guarda de Grabación y detección, o ValueError con un texto para mostrar."""
    nuevo = {k: numero(f, k, t, a, b) for k, (t, a, b) in GRABACION.items()}
    return {**nuevo, "sensibilidad": numero(f, "sensibilidad", "Sensibilidad al movimiento", 1, 500), "caras": int("caras" in f), "sonidos": int("sonidos" in f), "otros": int("otros" in f)}


RONDAS = (("quietas", "quietas", "Quietas, y giran si aparece una persona"), ("si", True, "Recorren el lugar y siguen a las personas"), ("no", False, "No giran solas"))


def desde_formulario(f, c):
    """Devuelve la configuración nueva o levanta ValueError con un texto para mostrar."""
    uno = lambda k: f.get(k, [""])[0]
    nuevo = {**c, "activo": "activo" in f, "caidas": "caidas" in f, "ronda": {"no": False, "quietas": "quietas"}.get(uno("ronda"), True), "sonidos": [k for k in oido.SONIDOS if f"avisa-{k}" in f], "dias": []}
    for k, limites in NUMEROS.items():
        nuevo[k] = numero(f, k, *limites)
    for i, dia in enumerate(DIAS):
        horas = []
        for k in ("desde", "hasta"):
            try:
                horas.append(datetime.strptime(uno(f"{k}{i}"), "%H:%M").strftime("%H:%M"))
            except ValueError:
                raise ValueError(f"{dia}: falta una hora o está mal escrita.") from None
        if f"abierto{i}" in f and horas[0] == horas[1]:
            raise ValueError(f"{dia}: las dos horas son iguales.")
        nuevo["dias"].append({"abierto": f"abierto{i}" in f, "desde": horas[0], "hasta": horas[1]})
    return nuevo


def fila_numero(k, texto, minimo, maximo, valor):
    return f"""<div class="fila"><label for="{k}">{texto}</label>
<input type="number" id="{k}" name="{k}" min="{minimo}" max="{maximo}" value="{valor}" required></div>"""


def pagina_grabacion(mensaje="", mal=False):
    g = leer_grabacion()
    opciones = {g["sensibilidad"]: f"Otra: {g['sensibilidad']}"} | SENSIBILIDAD
    formulario = '<form method="post">' + "".join(fila_numero(k, t, a, b, g[k]) for k, (t, a, b) in GRABACION.items()) + f"""
<div class="fila"><label for="sensibilidad">Sensibilidad al movimiento</label><select id="sensibilidad" name="sensibilidad">{"".join(
    f'<option value="{v}"{" selected" if v == g["sensibilidad"] else ""}>{t}</option>' for v, t in opciones.items())}</select></div>
<div class="fila">{llave("caras", "caras", "Reconocer caras", g["caras"])}</div>
<div class="fila">{llave("sonidos", "sonidos", "Reconocer gritos, vidrios rotos, alarmas, explosiones, ladridos y gente hablando", g["sonidos"])}</div>
<div class="fila">{llave("otros", "otros", "Registrar también colectivos, camiones, pájaros, mochilas, carteras y valijas", g["otros"])}</div>
<p class="ayuda">Los últimos quedan en el Historial solo si aparecen o se mueven, y no mandan avisos. Puede haber más errores que con las personas.</p>
<button name="accion" value="grabacion">Guardar los cambios</button></form>"""
    return marco("Grabación y detección", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<p class="ayuda">Los cambios se aplican enseguida, sin dejar de grabar. Si bajás los días, se borra el video más viejo.</p>{formulario}""", "/avisos/grabacion")


def pagina(c, mensaje="", mal=False):
    cuando = lambda t: datetime.fromtimestamp(t).strftime("%d/%m a las %H:%M") if t else "todavía ninguno"
    bien = estado["motor"] and time.time() - estado["motor"] < 60 and not estado["error"]
    dias = "".join(f"""<fieldset class="fila"><legend>{d}</legend>
{llave(f"a{i}", f"abierto{i}", f'Puede haber gente<span class="sr-only"> el {d.lower()}</span>', v["abierto"])}
<span class="horas"><label for="d{i}">Desde</label> <input type="time" id="d{i}" name="desde{i}" value="{v['desde']}" required>
<label for="h{i}">hasta</label> <input type="time" id="h{i}" name="hasta{i}" value="{v['hasta']}" required></span></fieldset>"""
                   for i, (d, v) in enumerate(zip(DIAS, c["dias"])))
    numeros = "".join(fila_numero(k, *v, c[k]) for k, v in NUMEROS.items())
    return marco("Avisos y horarios", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<p class="ayuda{"" if bien else " mal"}">{"El vigilante está funcionando." if bien else "Atención: el vigilante tiene un problema. " + html.escape(estado["error"])}
Último aviso: {cuando(estado["aviso"])}.</p>
<form method="post" style="display:contents">
<section class="tarjeta" id="avisos"><h2>Avisos</h2><p class="ayuda">Llegan al teléfono cuando hay una persona fuera de horario.</p>
<div class="fila">{llave("activo", "activo", "Avisar cuando haya una persona fuera de horario", c["activo"])}</div>
<div class="fila"><label for="ronda">Cámaras que giran</label><select id="ronda" name="ronda">{"".join(f'<option value="{v}"{" selected" if c.get("ronda", True) == guarda else ""}>{t}</option>' for v, guarda, t in RONDAS)}</select></div>{numeros}
<h3>Cámaras que dejan de grabar</h3><p class="ayuda">Avisa a los 5 minutos, a cualquier hora, y de nuevo cuando vuelve. Si apagaste los avisos o elegiste «Estoy en casa», espera.</p>
<div class="fila">{llave("caidas", "caidas", "Avisar si una cámara deja de grabar", c.get("caidas", True))}</div>
<h3>Sonidos</h3><p class="ayuda">Los disparos, los vidrios, los gritos y la gente hablando son alertas del Historial. Las alarmas y los ladridos quedan como un punto en la línea de tiempo. De las voces solo reconoce que hay, no lo que dicen. Elegí cuáles además avisan al teléfono, siempre fuera de horario. Depende del micrófono de cada cámara.</p>
{"".join(f'<div class="fila">{llave(f"avisa-{k}", f"avisa-{k}", v[0], k in c.get("sonidos", []))}</div>' for k, v in oido.SONIDOS.items())}</section>
<section class="tarjeta" id="horarios"><h2>Horarios</h2><p class="ayuda">Fuera de estas horas llega un aviso. Si un día queda apagado, avisa todo el día. Si la hora de cierre es menor que la de apertura, termina al día siguiente.</p>
{dias}<button name="accion" value="guardar">Guardar avisos y horarios</button></section></form>
<section class="tarjeta" id="telefono"><h2>Teléfono</h2><p>Los avisos llegan a la aplicación AIcam, en cada teléfono que los tenga prendidos en Ajustes, <a href="/avisos/navegador">Avisos en este aparato</a>.</p><p><strong>{"Ahora hay al menos un teléfono conectado, esperando avisos." if time.time() - escuchando[0] < 5 else "Ahora no hay ningún teléfono conectado: los avisos no llegan a la aplicación. Abrila en el teléfono y prendé los avisos."}</strong></p><p class="ayuda">También salen por la aplicación ntfy, en este canal: es opcional. No compartas el nombre: quien lo tenga puede leer los avisos.</p>
<p><code>{html.escape(c["canal"])}</code></p><form method="post"><button class="segundo" name="accion" value="probar">Mandar un aviso de prueba</button></form></section>""", "/avisos/")


def pagina_presencia(mensaje="", mal=False):
    d, c, camaras_ = presencia.leer(), leer(), {n: x for n, x in ronda.CAMARAS.items()}
    nombres = sorted(n for n in paginas.motor("faces") if n != "train")
    gente = ""
    for i, u in enumerate(ingreso.personas()):
        suyos = [f for f in d["telefonos"].values() if f["usuario"] == u]
        dice = " ".join(f"Su teléfono está {'cerca de la casa' if f['cerca'] else 'lejos de la casa'}, desde el {datetime.fromtimestamp(f['desde']):%d/%m a las %H:%M}." if f["cerca"] is not None else "Su teléfono todavía no sabe si está cerca." for f in suyos) or "Falta configurar su teléfono."
        gente += f"""<div class="fila"><label for="cara{i}">{html.escape(u)}</label><select id="cara{i}" name="cara-{html.escape(u)}">{opciones([("", "No participa"), *((n, "Es " + n.replace("_", " ")) for n in nombres)], d["caras"].get(u, ""))}</select><p class="ayuda">{dice}</p></div>"""
    return marco("Modo casa automático", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<p class="ayuda">Pasa solo a «Estoy en casa» cuando se cumplen dos cosas: el teléfono de alguien está cerca, y una cámara de la casa le reconoce la cara. Cuando se van todos, cambia de nuevo. Cada cambio llega como aviso.</p>
<p class="ayuda">En <a href="/avisos/zonas">Lugares del piso</a> se elige qué lugares avisan en cada modo; los restringidos avisan siempre, si no lo cambiás. Si elegís un modo a mano, vale hasta que alguien se vaya y vuelva. «Estoy en casa» dura 12 horas, y se renueva cuando te ve de nuevo.</p>
<p><a class="boton" href="/avisos/presencia/telefono">Configurar este teléfono</a></p>
<form method="post" style="display:contents"><section class="tarjeta"><h2>Funcionamiento</h2><div class="fila">{llave("activo", "activo", "Cambiar el modo solo", d["activo"])}</div>
<div class="fila"><label for="al_salir">Cuando se van todos</label><select id="al_salir" name="al_salir">{opciones(presencia.AL_SALIR.items(), d["al_salir"])}</select></div></section>
<section class="tarjeta"><h2>Quiénes participan</h2><p class="ayuda">Elegí qué cara conocida es cada usuario. Además, cada uno tiene que configurar su propio teléfono. Quien no participa no cuenta: si queda solo en la casa, igual se toma como que no hay nadie.</p>{gente}</section>
<section class="tarjeta"><h2>Cámaras que no son de la casa</h2><p class="ayuda">Estas siguen siempre los horarios, aunque el modo sea «Estoy en casa» o «Me voy», y las caras que ven no cuentan.</p>
{"".join(f'<div class="fila">{llave("aparte-" + n, "aparte-" + n, html.escape(x["titulo"]), n in c.get("aparte", ()))}</div>' for n, x in camaras_.items())}</section>
<p><button>Guardar</button></p></form>""", "/avisos/presencia")


def guardar_presencia(f):
    uno = lambda k: f.get(k, [""])[0]
    nombres, caras = [n for n in paginas.motor("faces") if n != "train"], {u: uno("cara-" + u) for u in ingreso.personas()}
    if uno("al_salir") not in presencia.AL_SALIR or any(n and n not in nombres for n in caras.values()):
        raise ValueError("Falta elegir algo. Volvé a cargar la página.")
    caras = {u: n for u, n in caras.items() if n}
    if len(set(caras.values())) != len(caras):
        raise ValueError("Dos usuarios tienen la misma cara.")
    guardar({**leer(), "aparte": [n for n in ronda.CAMARAS if "aparte-" + n in f]})
    presencia.cambiar("activo" in f, uno("al_salir"), caras)


ANTES = "/datos/perfil-antes.json"  # cómo estaba todo antes de la última restauración


def copia():
    """(huella, copia): la configuración entera, para guardar en los teléfonos. Sin claves, sin el canal de los avisos, sin fotos ni videos."""
    r = {"avisos": {k: v for k, v in leer().items() if k != "canal" and not k.startswith("modo")}, "grabacion": leer_grabacion(), "pisos": camaras.leer(pisos.ARCHIVO), "buscados": leer_buscados(),
         "presencia": {k: v for k, v in presencia.leer().items() if k != "telefonos"}, "camaras": {n: {k: v for k, v in c.items() if k in ("titulo", "modelo")} for n, c in camaras.leer(f"{ronda.DATOS}/camaras.json").items()},
         "rondas": {n: x for n in ronda.CAMARAS if (x := {k: v for k in ("areas", "casa") if (v := ronda.leer_json(f"{ronda.DATOS}/ronda/{n}/{k}.json"))})}}
    return hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()[:16], r


def restaurar(r):
    """Vuelve a poner una copia. Revisa todo antes de escribir nada, con las mismas reglas que las páginas. Las cámaras no se tocan: van en la copia para saber cuáles había."""
    try:
        a, g, x = r["avisos"], r["grabacion"], r["presencia"]
        prende = lambda d, *ks: {k: [""] for k in ks if d.get(k)}
        f = {**{k: [str(a[k])] for k in NUMEROS}, **prende(a, "activo"), **({"caidas": [""]} if a.get("caidas", True) else {}), "ronda": [{False: "no", "quietas": "quietas"}.get(a.get("ronda", True), "si")], **{f"avisa-{k}": [""] for k in a.get("sonidos", [])}}
        for i, d in enumerate(a["dias"]):
            f |= {f"desde{i}": [d["desde"]], f"hasta{i}": [d["hasta"]], **({f"abierto{i}": [""]} if d["abierto"] else {})}
        nuevos = {**desde_formulario(f, leer()), "aparte": [n for n in a.get("aparte", []) if n in ronda.CAMARAS]}
        graba = {**ajustes_nuevos({**{k: [str(g[k])] for k in (*GRABACION, "sensibilidad")}, **prende(g, "caras", "sonidos", "otros")}), "atentas": sorted(str(n) for n in g.get("atentas", []) if str(n).removesuffix("_fija") in ronda.CAMARAS)}
        piso = r["pisos"] or {"lugares": pisos.INICIALES, "pintado": {}}
        lugares = json.dumps([pisos.completar(p) for p in piso["lugares"]])
        pintado = {v: pisos.plegar(pisos.revisar(lugares, t)[1]) for v, t in piso["pintado"].items() if v.removesuffix("_fija") in ronda.CAMARAS}
        piso = {"lugares": pisos.revisar(lugares, f".{pisos.ANCHO * pisos.ALTO}")[0], "pintado": pintado}
        busca = {secrets.token_hex(4): {"texto": str(b["texto"])[:100], "minimo": b["minimo"]} for b in list(r["buscados"].values())[:20] if b["minimo"] in buscar.MINIMOS.values()}
        rondas = {n: {**({"areas": revisar_areas(json.dumps(v["areas"]))} if "areas" in v else {}), **({"casa": centro(v["casa"]["x"], v["casa"]["y"])} if "casa" in v else {})} for n, v in r["rondas"].items() if n in ronda.CAMARAS}
        if x["al_salir"] not in presencia.AL_SALIR:
            raise ValueError
        caras = {u: str(n) for u, n in x["caras"].items() if u in ingreso.personas() and "/" not in str(n)}
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ValueError("Esa copia está dañada o es de otra versión. No se cambió nada.") from None
    ronda.escribir_json(ANTES, copia()[1])
    guardar(nuevos)
    with candado:
        ronda.escribir_json(AJUSTES, graba)
        camaras.guardar(pisos.ARCHIVO, piso)
        ronda.escribir_json(buscar.BUSCADOS, busca)
        for n, v in rondas.items():
            for k, w in v.items():
                ronda.escribir_json(f"{ronda.DATOS}/ronda/{n}/{k}.json", w)
    presencia.cambiar(bool(x["activo"]), x["al_salir"], caras)


def pagina_perfil():
    return marco("Copias de la configuración", """<section class="tarjeta"><p>Cada teléfono con AIcam que tenga los avisos prendidos, y permiso para todo, guarda solo una copia de la configuración cada vez que cambia. Si la PC de las cámaras se rompe o se la llevan, se puede volver a poner desde cualquiera de ellos.</p>
<p class="ayuda">Guarda los avisos y horarios, los días de grabación, los lugares pintados, lo que se busca, adónde apuntan las cámaras y la lista de cámaras. No guarda videos, fotos, caras ni claves.</p>
<p class="ayuda">Para ver las copias y restaurar una, abrí esta misma pantalla en la aplicación AIcam, versión 1.3 o más nueva.</p><p><a class="boton segundo" href="/avisos/perfil/copia" download="aicam-configuracion.json">Descargar una copia en este aparato</a></p></section>""", "/avisos/perfil")


def aparatos(usuario):
    """Los anotados que puede ver y quitar: quien solo mira, los suyos."""
    return {i: n for i, n in ronda.leer_json(navegador.ARCHIVO, {}).items() if manda() or n["usuario"] == usuario}


def pagina_navegador(usuario, mensaje=""):
    lista = "".join(f"""<li class="fila"><span>{html.escape(n["aparato"])}, de {html.escape(n["usuario"])}, desde el {datetime.fromtimestamp(n["desde"]):%d/%m a las %H:%M}</span>
<form method="post" class="botones"><input type="hidden" name="id" value="{i}"><button class="segundo" name="accion" value="probar">Mandar una prueba<span class="oculto"> a {html.escape(n["aparato"])}</span></button><button class="segundo" name="accion" value="quitar">Quitar<span class="oculto"> {html.escape(n["aparato"])}</span></button></form></li>"""
                    for i, n in aparatos(usuario).items())
    return marco("Avisos en este aparato", f"""<p role="status" class="mensaje">{html.escape(mensaje)}</p>
<p class="ayuda">Los mismos avisos que llegan a la aplicación AIcam, pero directo del navegador y sin instalar nada. Al tocar el aviso se abre la detección. El texto viaja cifrado.</p>
<section class="tarjeta"><h2>Este aparato</h2><p role="status" id="aparato"></p><button id="prender" data-clave="{navegador.publica()}" hidden>Prender los avisos acá</button></section>
<section class="tarjeta"><h2>Aparatos que reciben avisos</h2>{f'<ul class="lista">{lista}</ul>' if lista else '<p class="vacio">Todavía ninguno.</p>'}</section><script src="/avisos/navegador.js"></script>""", "/avisos/navegador")


def pagina_ia():
    camaras = paginas.titulos()
    opciones = paginas.opciones(camaras.items(), "")
    return marco("Lo que ve la IA", f"""<section class="tarjeta"><h2>En vivo</h2>
<p class="ayuda">Los recuadros marcan lo que la IA reconoce, con su nombre. Se pueden sacar en Opciones.</p>
<div class="cuadro"><img class="video" id="video" alt="Imagen en vivo. Lo detectado está escrito abajo."><div id="marcas" aria-hidden="true"></div></div><p class="ayuda" id="falla"></p>
<p class="resumen" id="resumen" role="status" aria-live="polite">Cargando.</p><ul class="lista" id="detalle" aria-label="Detalle de lo detectado"></ul>
<div id="todo"><h3>Objetos y personas detectadas</h3><p class="ayuda" id="cuantos">Cargando.</p><ul class="lista" id="objetos" aria-label="Objetos y personas detectadas"></ul></div></section>
<section class="tarjeta"><h2>Opciones</h2><p class="ayuda">Cambian solo lo que se muestra acá, no la grabación ni los avisos.</p>
<div class="fila"><label for="camara">Cámara</label><select id="camara">{opciones}</select></div>
<div class="fila">{llave("cosas", "cosas", "Objetos y personas detectadas", True)}</div>
<div class="fila">{llave("voz", "voz", "Que el lector de pantalla anuncie los cambios", True)}</div>
<div class="fila">{llave("movimiento", "movimiento", "Marcar dónde hay movimiento", False)}</div>
<div class="fila">{llave("zonas", "zonas", "Marcar las partes de la imagen que está analizando", False)}</div></section>
<script src="/avisos/ia.js"></script>""", "/avisos/ia")


def donde_ignora(d):
    """Lo mismo que se ve pintado de verde, en palabras. d: lo que contesta el motor."""
    if d is None:
        return "La cámara se acaba de mover o de prender. Probá de nuevo en unos segundos."
    if not d["total"]:
        return "No ignora nada: cualquier movimiento le llama la atención."
    nombres = [["arriba a la izquierda", "arriba en el centro", "arriba a la derecha"], ["a la izquierda", "en el centro", "a la derecha"], ["abajo a la izquierda", "abajo en el centro", "abajo a la derecha"]]
    lugares = sorted(((p, n) for f, g in zip(d["partes"], nombres) for p, n in zip(f, g) if p > 0), key=lambda x: -x[0])
    cuanto = lambda p: "casi todo" if p > .85 else "la mayor parte" if p > .5 else "una parte" if p > .15 else "muy poco"
    return f"Ignora el {max(round(100 * d['total']), 1)} % de la imagen. " + "; ".join(f"{n}, {cuanto(p)}" for p, n in lugares).capitalize() + "."


def pagina_ignorado(mensaje=""):
    lista, atentas = "", leer_grabacion().get("atentas", [])
    for n, c in paginas.motor("estado")["camaras"].items():
        titulo, usa = html.escape(c["titulo"]), n not in atentas
        if not usa:
            ve = "<p>Atiende todo: cualquier movimiento le llama la atención.</p>"
        elif c.get("bien"):
            ve = f"""<p>{donde_ignora(paginas.motor("ignorado/" + n))}</p><img class="video" src="/api/{n}/latest.jpg?ignorado=1&amp;h=720&amp;t={time.time():.0f}" alt="{titulo}, con lo que ignora pintado de verde" width="1280" height="720">"""
        else:
            ve = '<p class="vacio">Sin imagen en este momento.</p>'
        lista += f"""<section class="tarjeta"><h2>{titulo}</h2><form method="post" class="renglon"><input type="hidden" name="camara" value="{n}">{llave("usa-" + n, "usa", f"Ignorar el movimiento de siempre<span class='oculto'> en {titulo}</span>", usa)}<button class="segundo">Guardar<span class="oculto"> {titulo}</span></button></form>{ve}</section>"""
    return marco("Movimiento que se ignora", f"""{f'<p role="status" class="mensaje">{html.escape(mensaje)}</p>' if mensaje else ""}<p class="ayuda">En lo pintado de verde algo se mueve seguido, como un árbol, y ese movimiento ya no llama la atención. Lo aprende solo, y si deja de moverse lo olvida al día siguiente.</p>
<p class="ayuda">A las personas las busca igual en toda la imagen, pero en lo verde no se acerca a mirar cuando algo se mueve: alguien muy lejos puede costarle más. En una cámara que gira se muestra lo de adonde apunta ahora.</p>
<p class="ayuda">Si lo apagás en una cámara, atiende todo lo que se mueva: con árboles y viento le da más trabajo a la PC y guarda más video.</p><p><a class="boton segundo" href="/avisos/ignorado">Actualizar</a></p>{lista}""", "/avisos/ignorado")


def pagina_caras():
    if not leer_grabacion()["caras"]:
        return cartel("Caras conocidas", "El reconocimiento de caras está apagado. Se prende en Grabación y detección.",
                      '<a class="boton" href="/avisos/grabacion">Ir a prenderlo</a>')
    return marco("Caras conocidas", """<p role="status" class="mensaje" id="mensaje"></p>
<section class="tarjeta"><h2>Cargar una persona con fotos</h2><p class="ayuda">No hace falta si ya la vio una cámara: alcanza con ponerle el nombre en su detección o en Caras sin nombre. Una sola persona por foto, de frente y con buena luz. Conviene cargar varias. Pedile permiso antes: las fotos quedan solo en esta PC.</p>
<form id="cargar"><div class="fila"><label for="nombre">Nombre</label><input type="text" id="nombre" maxlength="40" autocomplete="off" required></div>
<div class="fila"><label for="fotos">Fotos</label><input type="file" id="fotos" accept="image/*" multiple required></div><button>Cargar fotos</button></form></section>
<section class="tarjeta"><h2>Personas cargadas</h2><p id="vacio">Todavía no hay ninguna.</p><ul class="lista" id="personas"></ul></section>
<section class="tarjeta"><h2>Caras sin nombre</h2><p id="recortes"></p><p class="ayuda">Son caras que vieron las cámaras y no se reconocieron. Escribí quién es, aunque sea alguien nuevo: queda como conocida, y las otras muy parecidas reciben el nombre solas. Se borran solas a los 30 días.</p><datalist id="conocidas"></datalist>
<ul class="lista" id="sinnombre"></ul></section><script src="/avisos/caras.js"></script>""", "/avisos/caras")


def pagina_rondas():
    opciones = "".join(f'<option value="{n}">{html.escape(c["titulo"])}</option>' for n, c in ronda.CAMARAS.items() if c["ruta"])
    momentos = "".join(f'<option value="{k}">{v}</option>' for k, v in ronda.MOMENTOS.items())
    return marco("Cámaras que giran", f"""<p role="status" class="mensaje" id="mensaje"></p>
<section class="tarjeta"><div class="fila"><label for="camara">Cámara</label><select id="camara">{opciones}</select></div>
<p class="resumen" id="estado"></p><p id="paradas"></p></section>
<section class="tarjeta"><h2>Imagen del entorno</h2><p class="ayuda">La cámara da la vuelta completa y arma una sola imagen, de izquierda a derecha y de arriba hacia abajo. Tarda entre cinco y quince minutos.</p>
<div class="entorno" id="entorno" tabindex="0" role="region" aria-label="Imagen del entorno, se desplaza a los costados" hidden><div class="lienzo" id="lienzo"><img id="imagen" alt="Imagen del entorno."></div></div>
<div class="fila"><label for="momento">Ver la imagen</label><select id="momento"><option value="">Principal</option>{momentos}</select></div>
<button class="segundo" id="dibujar" aria-pressed="false" hidden>Dibujar un área</button> <button id="sacar">Sacar la imagen del entorno</button></section>
<section class="tarjeta" id="lugar" hidden><h2>Adónde apunta</h2><p class="ayuda">El recuadro es lo que ve la cámara. Arrastralo sobre la imagen del entorno, o tocá la imagen donde quieras ponerlo. También se puede con números: a lo ancho, 0 es el borde izquierdo y 100 el derecho; en altura, 0 es arriba de todo y 100 abajo de todo.</p>
<div class="fila"><label for="x">Centro a lo ancho</label><input type="number" id="x" min="0" max="100" step="1"></div><div class="fila"><label for="y">Centro en altura</label><input type="number" id="y" min="0" max="100" step="1"></div>
<p class="botones"><button id="apuntar">Apuntar la cámara ahí</button><a class="boton segundo" id="ver" href="/">Ver la cámara en vivo</a></p></section>
<section class="tarjeta"><h2>Control de cambios</h2><p class="ayuda">Al amanecer, de día, al atardecer y de noche la cámara repite la vuelta, a una hora distinta cada día, y la compara con la anterior del mismo momento. Si no reconoce nada, avisa al teléfono que la movieron.</p>
<ul class="lista" id="cambios"></ul></section>
<section class="tarjeta" id="patrulla" hidden><h2>Áreas para patrullar</h2><p class="ayuda">Se dibujan sobre la imagen, arrastrando de una esquina a la otra, o se cargan con números. A lo ancho, 0 es el borde izquierdo de la imagen y 100 el derecho. En altura, 0 es arriba de todo y 100 abajo de todo. El recorrido se calcula solo. Sin áreas, la cámara no patrulla.</p>
<p id="vacio">Todavía no hay ninguna.</p><ul class="lista" id="areas"></ul>
<button class="segundo" id="agregar">Agregar un área</button> <button id="guardar">Guardar áreas</button></section><script type="module" src="/avisos/rondas.js"></script>""", "/avisos/rondas")


def en_entorno(vista):
    """Si las zonas de esa vista van sobre la imagen del entorno, porque gira, y no sobre la de la cámara."""
    return vista in ronda.CAMARAS and bool(ronda.CAMARAS[vista]["ruta"])


def pagina_zonas():
    numero = lambda k, texto, v: f'<p><label for="{k}">{texto}</label><input type="number" id="{k}" min="0" max="100" value="{v}"></p>'
    con = [html.escape(c["titulo"]) for c in ronda.CAMARAS.values() if c.get("habla")]
    parlantes = f"Solo las que tienen parlante pueden: {', '.join(con)}." if con else "Ninguna cámara tiene parlante."
    return marco("Lugares del piso", f"""<p role="status" class="mensaje" id="mensaje"></p>
<p class="ayuda">Pintá sobre la imagen qué es cada parte del piso. Cuenta el lugar donde la persona pisa. Si pisa donde no puede haber gente y la segunda mirada confirma que es una persona, llega un aviso al teléfono. En lo que queda sin pintar vale el horario general de Avisos y horarios.</p>
<section class="tarjeta"><div class="fila"><label for="camara">Cámara</label><select id="camara">{paginas.opciones(paginas.titulos().items(), "")}</select></div>
<p class="ayuda" id="dos" hidden>Esta cámara tiene dos vistas: pintá las dos.</p><p id="sin" hidden>Esta cámara gira y todavía no tiene su imagen del entorno. Se saca en <a href="/avisos/rondas">Cámaras que giran</a>.</p></section>
<section class="tarjeta" id="taller"><h2>Pintar</h2>
<div class="botones" role="group" aria-label="Con qué pintar" id="paleta"></div>
<div class="renglon"><p><label for="herramienta">Herramienta</label><select id="herramienta"><option value="pincel">Pincel</option><option value="balde">Balde: llena lo que está rodeado</option></select></p>
<p><label for="grosor">Tamaño del pincel</label><select id="grosor"><option value="1">Fino</option><option value="3" selected>Mediano</option><option value="7">Grueso</option></select></p>
<button class="segundo" id="pintar" aria-pressed="true">Pintar con el dedo o el mouse</button><button class="segundo" id="deshacer" disabled>Deshacer</button><button class="segundo" id="limpiar">Despintar todo</button></div>
<div class="botones" id="girar" role="group" aria-label="Girar la imagen" hidden><button class="segundo" id="izquierda">Girar a la izquierda</button><button class="segundo" id="derecha">Girar a la derecha</button></div>
<div class="entorno" id="entorno" tabindex="0" role="region" aria-label="Imagen, se desplaza a los costados"><div class="lienzo dibujando" id="lienzo"><img id="imagen" alt="Imagen de la cámara. Lo pintado está escrito abajo."><canvas id="capa" width="{pisos.ANCHO}" height="{pisos.ALTO}" aria-hidden="true"></canvas></div></div>
<h3>Lo pintado</h3><ul class="lista" id="resumen" role="status"></ul><p role="status" id="gente"></p>
<details class="filtro"><summary>Pintar sin dibujar</summary><p class="ayuda">Pinta un rectángulo con el lugar elegido arriba. Los números van de 0 a 100: a lo ancho, de izquierda a derecha; en altura, de arriba hacia abajo.</p>
<div class="renglon">{numero("desde", "Izquierda", 0)}{numero("hasta", "Derecha", 100)}{numero("arriba", "Arriba", 50)}{numero("abajo", "Abajo", 100)}<button class="segundo" id="llenar">Pintar el rectángulo</button><button class="segundo" id="aca" disabled>Pintar donde está la persona</button></div></details></section>
<section class="tarjeta"><h2>Lugares</h2><p class="ayuda">Son los mismos para todas las cámaras. En los que tienen horario, avisa fuera de ese horario.</p>
<p class="ayuda">En cada lugar elegís qué hace con «Estoy en casa» y con «Me voy». Si cambiás cuándo puede haber gente, esas dos opciones vuelven a lo de costumbre: revisalas. Las cámaras que no son de la casa siguen siempre los horarios.</p>
<p class="ayuda">El aviso por quedarse mucho rato vale a cualquier hora, también en los lugares públicos, salvo que en ese modo el lugar no avise nada. El de los autos cuenta desde que se detienen: el que ya estaba estacionado no avisa.</p>
<p class="ayuda">El nivel de alerta vale para todos los avisos de ese lugar. «Con confirmación» se repite cada minuto, hasta {INSISTE} veces, hasta que alguien toque Confirmar. Al confirmar se termina la espera entre avisos de ese lugar: si entra alguien de nuevo, avisa enseguida.</p>
<p class="ayuda">No avisar por caras conocidas vale solo para lo pintado, y hace que los demás avisos de ese lugar tarden unos 10 segundos. No es una llave: la cámara puede confundir una cara, y de lejos o de noche casi nunca las reconoce, así que un conocido igual puede hacer sonar el aviso.</p>
<p class="ayuda">La advertencia por el parlante suena en la cámara cuando sale un aviso por una persona en ese lugar, con la misma espera entre uno y otro. {parlantes}</p>
<ul class="lista" id="lugares"></ul><p><button class="segundo" id="agregar">Agregar un lugar</button></p></section>
<p><button id="guardar">Guardar todo</button></p><script type="module" src="/avisos/zonas.js"></script>""", "/avisos/zonas")


def revisar_areas(texto):
    """Áreas que llegan de la página, ya limpias, o ValueError con un texto para mostrar."""
    try:
        areas = [{"nombre": str(a["nombre"]).strip()[:40] or "Sin nombre", **{k: float(a[k]) for k in ("desde", "hasta", "arriba", "abajo")}} for a in json.loads(texto)]
    except (ValueError, TypeError, KeyError):
        raise ValueError("Las áreas llegaron mal.") from None
    if len(areas) > 12:
        raise ValueError("Son demasiadas áreas: el máximo es 12.")
    for a in areas:
        for k, q, lados in (("desde", "hasta", "la izquierda tiene que ser menor que la derecha"), ("arriba", "abajo", "arriba tiene que ser menor que abajo")):
            if not (0 <= a[k] < a[q] <= 1 and a[q] - a[k] >= .01):
                raise ValueError(f"{a['nombre']}: {lados}, y los dos números entre 0 y 100.")
    return areas


def centro(x, y):
    """Adónde apuntar la cámara, de 0 a 1 en la imagen del entorno, o ValueError con un texto para mostrar."""
    try:
        r = {"x": float(x), "y": float(y)}
    except ValueError:
        r = {}
    if not r or not all(0 <= v <= 1 for v in r.values()):
        raise ValueError("Los dos números tienen que estar entre 0 y 100.")
    return r


def datos_ronda(camara):
    d, c = f"{ronda.DATOS}/ronda/{camara}/", ronda.CAMARAS[camara]
    pano, ruta = ronda.leer_json(d + "panorama.json"), ronda.leer_json(d + "ruta.json", {})
    pano = pano if pano and "lente" in pano else None  # las viejas estaban armadas de otra forma: hay que sacarla de nuevo
    cambios = ronda.leer_json(d + "cambios.json", {})
    return {"cambios": [{"momento": k, "titulo": v, "hay": os.path.exists(f"{d}{k}/panorama.jpg"), **cambios.get(k, {})} for k, v in ronda.MOMENTOS.items()],
            "estado": ronda.leer_json(d + "estado.json", {}).get("texto", ""), "areas": ronda.leer_json(d + "areas.json", []),
            "sacada": pano and pano["sacada"], "pedida": os.path.exists(d + "pedido"),
            "paradas": ruta.get("vistas", []) if pano else [], "quieta": leer().get("ronda", True) == "quietas", "casa": ronda.leer_json(d + "casa.json", {"x": .5, "y": .5}),
            "vista": pano and {"ancho": c["ancho"] / pano["largo"], "alto": c["alto"] / pano["altura"], "filas": [[(y + c["alto"] / 2) / pano["altura"], k] for y, k in pano["filas"]]}}


def seguros(objetos, opiniones, ahora):
    """Lo que se le dice a la gente que se ve: sin las dudas ni lo que descartó la segunda opinión."""
    return [o for o in objetos if o["firme"] and (o["label"] != "person" or opinion.avisar({"id": o["id"], "start_time": o["desde"]}, opiniones, ahora))]


def datos_camaras():
    """Lo que muestran las páginas en vivo: cómo está cada cámara, qué ve y qué está haciendo la ronda."""
    todo, ve, opiniones = paginas.motor("estado", espera=8), paginas.motor("actividad", espera=8), ronda.leer_json(opinion.ARCHIVO, {})
    for n, c in todo["camaras"].items():
        c["objetos"] = seguros(ve.get(n, []), opiniones, time.time())
        c["ronda"] = ronda.leer_json(f"{ronda.DATOS}/ronda/{n}/estado.json", {}).get("texto", "") if c["mueve"] and c["bien"] else ""
    return {"camaras": todo["camaras"]}


def pedazo(rango, largo):
    """(desde, hasta) de lo que pide el navegador de un archivo, o None si lo quiere entero."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", rango or "")
    if not m or not any(m.groups()):
        return None
    a, b = (int(x) if x else None for x in m.groups())
    if a is None:
        return max(largo - b, 0), largo - 1
    return a, min(largo - 1, b if b is not None else largo - 1)


CLIPS, TOPE_VIDEOS, TOPE_PESO = "/datos/motor/clips/", 100, 2 << 30  # de lo que se descarga junto de un caso
bajando = threading.Lock()  # de a un caso por vez, para no cargar la PC


def empaquetar(salida, caso, camaras):
    """Escribe el .zip a medida que lo arma: un video por vez, sin guardarlo ni comprimirlo. Lo que falla queda dicho en el resumen."""
    creado, hechos = datetime.fromtimestamp(caso["creado"]), []
    with zipfile.ZipFile(salida, "w") as z:
        for n, g in enumerate(caso["guardados"], 1):
            desde, hasta = datetime.fromtimestamp(g["desde"]), datetime.fromtimestamp(g["hasta"])
            camara = camaras.get(g["camara"], g["camara"])
            nombre = f"{n:03d} {desde:%Y-%m-%d %H-%M-%S} {re.sub(r'[^\w -]', '', camara)[:40].strip()}"
            info = zipfile.ZipInfo(nombre + ".mp4", max(desde.timetuple()[:6], (1980, 1, 1, 0, 0, 0)))
            foto, texto_foto, texto_video = None, "no hay", info.filename
            if g["evento"]:
                try:
                    with urlopen(f"{MOTOR}/api/events/{quote(g['evento'], safe='')}/snapshot.jpg", timeout=20) as r:
                        foto, texto_foto = r.read(), nombre + ".jpg"
                except Exception as x:
                    print("caso, foto:", type(x).__name__, x, file=sys.stderr, flush=True)
                    texto_foto = "no se pudo incluir"
            if foto:
                z.writestr(zipfile.ZipInfo(texto_foto, info.date_time), foto)
            try:
                ruta = CLIPS + os.path.basename(paginas.motor(f"clip/{quote(g['camara'], safe='')}?" + urlencode({"desde": g["desde"], "hasta": g["hasta"]}), espera=250)["archivo"])
                f = open(ruta, "rb")
            except Exception as x:
                print("caso, video:", type(x).__name__, x, file=sys.stderr, flush=True)
                f, texto_video = None, "NO SE PUDO INCLUIR"
            if f:
                with f:
                    try:
                        os.remove(ruta)  # se sigue leyendo igual, y no se van juntando en el disco
                    except OSError:
                        pass
                    info.file_size = os.fstat(f.fileno()).st_size
                    with z.open(info, "w") as w:
                        while True:
                            try:
                                x = f.read(1 << 18)
                            except OSError:
                                texto_video += " (INCOMPLETO: falló la lectura)"
                                break
                            if not x:
                                break
                            w.write(x)
            hechos.append(f"{n}. {g['nombre'] or 'Video'}. {camara}\nDesde: {paginas.DIAS[desde.weekday()]} {desde:%d/%m/%Y, %H:%M:%S}\nHasta: {paginas.DIAS[hasta.weekday()]} {hasta:%d/%m/%Y, %H:%M:%S}\nVideo: {texto_video}\nFoto: {texto_foto}\n")
        fallas = sum("\nVideo: NO SE PUDO" in h or "(INCOMPLETO" in h for h in hechos)
        aviso = f"Atención: videos que no se pudieron incluir enteros: {fallas} de {len(hechos)}. Está dicho en cada uno.\n" if fallas else ""
        z.writestr("resumen.txt", "\n".join([f"Caso: {caso['nombre']}\nCreado: {creado:%d/%m/%Y}\n{aviso}", f"Notas:\n{caso['notas'] or 'sin notas'}\n", *hechos]))


@functools.lru_cache(None)  # hasta que el programa se reinicie: así lo que se entrega siempre es lo que dice la versión
def fijo(ruta):
    """(contenido, versión) de un archivo de la interfaz. La versión sale del contenido, incluidas las de los archivos que nombra."""
    if ruta == "/video-rtc.js":
        with urlopen(f"http://{urlsplit(MOTOR).hostname}:1984/video-rtc.js", timeout=10) as r:
            b = r.read()
    else:
        with open(os.path.dirname(os.path.abspath(__file__)) + "/" + os.path.basename(ruta), "rb") as f:
            b = f.read()
    if ruta.endswith((".js", ".css")):
        b = FIJO.sub(versionada, b.decode()).encode()
    return b, hashlib.sha256(b).hexdigest()[:12]


def versionada(m):
    """La dirección de un archivo fijo, con su versión: así el aparato lo guarda para siempre, y si cambia es otra dirección."""
    return f"{m[1]}?v={fijo(m[1])[1]}" if m[1] in ESTATICOS or m[1] == "/video-rtc.js" else m[1]


def con_version(pagina):
    try:
        return FIJO.sub(versionada, pagina)
    except OSError:  # el motor todavía no arrancó: sin versión anda igual
        return pagina


def interfaz():
    """Todos los archivos fijos, para llevarlos adentro de la aplicación: {dirección con versión: contenido}."""
    return {f"{r}?v={fijo(r)[1]}": fijo(r)[0] for r in (*ESTATICOS, "/video-rtc.js") if FIJO.search(f'"{r}"')}


enviando = {}  # cámara -> la conexión del teléfono que está mandando


class Web(BaseHTTPRequestHandler):
    timeout = 60  # nadie deja una conexión abierta sin usarla
    server_version, sys_version = "AIcam", ""
    cada = 10  # segundos entre una mirada y otra a si sigue abierta la sesión de quien ve en vivo

    def handle_one_request(self):
        acceso.permiso = ""  # cada pedido empieza sin permiso, aunque llegue por la misma conexión que otro
        super().handle_one_request()

    def ruta(self):
        """El puerto 8972 recibe lo de /avisos, ya sin ese comienzo."""
        u = urlsplit(("/avisos" if self.server.server_port == 8972 else "") + self.path)
        return u.path, {k: v[0] for k, v in parse_qs(u.query).items()}

    def sesion(self):
        try:
            return SimpleCookie(self.headers.get("Cookie", ""))["aicam"].value
        except (KeyError, CookieError):
            return ""

    def desde(self):
        """Dirección de quien pide. La escribe Tailscale: acá solo se llega desde esta misma PC."""
        return self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or self.client_address[0]

    def cabeceras(self, codigo, tipo, largo, **mas):
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo + ("; charset=utf-8" if tipo.startswith(("text", "application")) else ""), "Content-Length": largo, "Cache-Control": "no-store", "X-Frame-Options": "DENY",
                     "Referrer-Policy": "same-origin", "X-Content-Type-Options": "nosniff", "Strict-Transport-Security": "max-age=31536000",
                     "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                     **{k.replace("_", "-"): v for k, v in mas.items()}}.items():
            if v is not None:
                self.send_header(k, str(v))
        self.end_headers()

    def responder(self, texto, codigo=200, tipo="text/html", **mas):
        b = texto if isinstance(texto, bytes) else (con_version(texto) if tipo == "text/html" else texto).encode()
        if tipo == "text/html" and len(b) > 1000 and "gzip" in self.headers.get("Accept-Encoding", ""):
            b, mas = gzip.compress(b, 5), {**mas, "Content_Encoding": "gzip"}
        self.cabeceras(codigo, tipo, len(b), **mas)
        self.wfile.write(b)

    def galleta(self, sesion):
        return f"aicam={sesion}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={ingreso.DIAS * 86400 if sesion else 0}"

    def ir(self, ruta, galleta=None):
        self.responder("", 303, Location=ruta, **({"Set_Cookie": self.galleta(galleta)} if galleta is not None else {}))

    def nuevos(self, n):
        """Los avisos que salieron después del número n, para la aplicación. Si no hay ninguno, espera un rato a que salga. Sin n, contesta por cuál va."""
        quien = ingreso.quien_es(self.sesion())
        presencia.anotar(ingreso.huella(self.sesion()), quien, self.headers.get("X-AIcam-Casa"), time.time())  # en un encabezado: un enlace de otra página no lo puede mandar
        ultimo = lambda: (aprender.hacer("SELECT max(n) FROM mandados") or [(0,)])[0][0] or 0
        fin, n, hasta = time.time() + ESPERA, int(n) if re.fullmatch(r"[0-9]{1,15}", n) else None, ultimo()
        while hasta == n and time.time() < fin:
            escuchando[0] = time.time()
            time.sleep(1)
            hasta = ultimo()
        if not ingreso.quien_es(self.sesion()):  # se la pueden cerrar mientras espera
            return self.responder("Hay que ingresar", 401, "text/plain")
        van = aprender.hacer("SELECT * FROM mandados WHERE n > ? AND n <= ? AND hora > ? ORDER BY n DESC LIMIT 20", n, hasta, time.time() - 86400)[::-1] if n is not None else []
        self.responder(json.dumps({"hasta": hasta, "avisos": [dict(a) for a in van], **({"perfil": copia()[0]} if manda() else {})}), tipo="application/json", Set_Cookie=self.galleta(self.sesion()))

    def telefono(self, camara):
        """Le pasa a go2rtc el video que va mandando el teléfono (FLV, en pedazos). Se vuelve a armar cada pedazo: a go2rtc solo le llegan datos, nunca otro pedido."""
        self.close_connection = True
        if self.headers.get("Transfer-Encoding", "").lower() != "chunked":
            return self.responder("Falta el video", 411, "text/plain")
        anterior, enviando[camara] = enviando.get(camara), self.connection
        if anterior:  # el mismo teléfono que se reconectó, u otro que toma su lugar
            try:
                anterior.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.connection.settimeout(20)
        visto = 0
        try:
            with socket.create_connection((urlsplit(MOTOR).hostname, 1984), 10) as otro:
                otro.settimeout(20)
                otro.sendall(f"POST /api/stream.flv?dst={quote(camara)} HTTP/1.1\r\nHost: go2rtc\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n".encode())
                while True:
                    if time.time() - visto > self.cada:  # si le cerraron la sesión o le sacaron el permiso, se corta
                        visto, quien = time.time(), ingreso.quien_es(self.sesion())
                        if not quien or ingreso.permiso_de(quien) != "todo":
                            return self.responder("Hay que ingresar", 401, "text/plain")
                    largo = int(self.rfile.readline(20).split(b";")[0], 16)
                    if not 0 < largo <= 1 << 20:
                        break
                    b = self.rfile.read(largo + 2)
                    if len(b) != largo + 2:
                        break
                    otro.sendall(b"%x\r\n" % largo + b[:largo] + b"\r\n")
        except (OSError, ValueError):  # se cortó de un lado o del otro: el teléfono reintenta
            pass
        finally:
            if enviando.get(camara) is self.connection:
                del enviando[camara]

    def un_fijo(self, ruta, q):
        try:
            b, version = fijo(ruta)
        except OSError:
            return self.responder("El sistema se está iniciando", 503, "text/plain")
        return self.responder(b, tipo=ESTATICOS.get(ruta, "text/javascript"), **({"Cache_Control": "private, max-age=31536000, immutable"} if q.get("v") == version else {}))

    def pasar(self, metodo="GET", cuerpo=None):
        """Le pasa el pedido al motor y devuelve lo que conteste. La ruta es la misma que se revisó, no lo que vino escrito alrededor."""
        u = urlsplit(self.path)
        try:
            with urlopen(Request(MOTOR + u.path + "?" + u.query, cuerpo, method=metodo), timeout=60) as r:
                # la aplicación guarda las fotos que ya no cambian; un navegador no, porque puede ser compartido
                foto = metodo == "GET" and re.match(r"/api/events/(\d+)[\d.]*-[0-9a-f]+/(?:thumbnail|snapshot)\.jpg$", u.path)
                guardar = foto and time.time() - int(foto[1]) > 3600 and "AIcamApp/" in self.headers.get("User-Agent", "")
                return self.responder(r.read(), r.status, r.headers.get_content_type(), **({"Cache_Control": "private, max-age=2592000, immutable"} if guardar else {}))
        except HTTPError as x:
            return self.responder(x.read(), x.code, x.headers.get_content_type())

    def en_vivo(self, camara):
        """Une al navegador con go2rtc, que habla por esta misma conexión (websocket)."""
        clave, protocolo = self.headers.get("Sec-WebSocket-Key", ""), self.headers.get("Sec-WebSocket-Protocol", "")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not re.fullmatch(r"[A-Za-z0-9+/]{22}==", clave) or not re.fullmatch(r"[\w-]*", protocolo) or self.ajeno():
            return self.responder("No permitido", 403)
        todas = paginas.motor("estado")["camaras"]
        if camara not in todas:
            return self.responder("No existe esa cámara", 404)
        self.close_connection = True
        with socket.create_connection((urlsplit(MOTOR).hostname, 1984), 10) as otro:
            otro.sendall((f"GET /api/ws?src={quote(todas[camara]['vivo'])} HTTP/1.1\r\nHost: go2rtc\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {clave}\r\n"
                          + (f"Sec-WebSocket-Protocol: {protocolo}\r\n" if protocolo else "") + "\r\n").encode())
            empieza = b""
            while b"\r\n\r\n" not in empieza and len(empieza) < 8192 and (x := otro.recv(4096)):
                empieza += x
            if not re.match(rb"HTTP/1\.[01] 101 ", empieza):  # si no aceptó, seguiría atendiendo pedidos por esta conexión, y go2rtc obedece cualquiera: no hay que dejarle pasar nada
                return self.responder("El video no está disponible", 502)
            self.connection.sendall(empieza)
            for s in (otro, self.connection):
                s.settimeout(120)

            visto = [time.time()]

            def sigue():
                if time.time() - visto[0] < self.cada:
                    return True
                visto[0] = time.time()
                return bool(ingreso.quien_es(self.sesion()))

            def pasar(a, b):
                while a is self.connection or sigue():  # si le cerraron la sesión, el video se corta
                    try:
                        x = a.recv(65536)
                        if not x:
                            break
                        b.sendall(x)
                    except TimeoutError:
                        if a is otro:  # el navegador casi no habla, pero la cámara siempre manda algo
                            break
                    except OSError:
                        break
                for s in (a, b):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

            ida = threading.Thread(target=pasar, args=(self.connection, otro), daemon=True)
            ida.start()
            pasar(otro, self.connection)
            ida.join()

    def video(self, q):
        try:
            archivo = paginas.motor(f"clip/{quote(q['camara'], safe='')}?" + urlencode({k: float(q[k]) for k in ("desde", "hasta")} | {"rapido": int("rapido" in q)}), espera=250)["archivo"]
            f = open("/datos/motor/clips/" + os.path.basename(archivo), "rb")
        except (HTTPError, KeyError, ValueError, FileNotFoundError):
            return self.responder("No hay nada grabado", 404)
        with f:
            largo = os.fstat(f.fileno()).st_size
            r = pedazo(self.headers.get("Range"), largo)
            if r and r[0] > r[1]:
                return self.responder("", 416, Content_Range=f"bytes */{largo}")
            a, b = r or (0, largo - 1)
            mas = {"Accept_Ranges": "bytes", **({"Content_Range": f"bytes {a}-{b}/{largo}"} if r else {}),
                   **({"Content_Disposition": f'attachment; filename="{os.path.basename(archivo)}"'} if "bajar" in q else {})}
            self.cabeceras(206 if r else 200, "video/mp4", b - a + 1, **mas)
            f.seek(a)
            falta = b - a + 1
            while falta and (x := f.read(min(falta, 1 << 18))):
                self.wfile.write(x)
                falta -= len(x)

    def bajar_caso(self, q):
        volver = '<a class="boton segundo" href="/casos">Volver a los casos</a>'
        c = paginas.un_caso(q, peso=1)
        if not c:
            return self.responder(cartel("Casos", "Ese caso no existe o ya se borró.", volver), 404)
        if len(c["guardados"]) > TOPE_VIDEOS or c["peso"] > TOPE_PESO:
            return self.responder(cartel("Es demasiado para descargar junto", f"Este caso tiene {len(c['guardados'])} videos y pesa {c['peso'] / (1 << 30):.1f} GB. Se pueden descargar juntos hasta {TOPE_VIDEOS} videos y {TOPE_PESO >> 30} GB. Podés repartirlo en dos casos, o descargar los videos de a uno.", volver), 413)
        camaras = paginas.titulos()
        if not bajando.acquire(blocking=False):
            return self.responder(cartel("Hay otra descarga en marcha", "Se descarga un caso por vez. Probá de nuevo cuando termine la otra.", volver), 503)
        try:
            self.cabeceras(200, "", None, Content_Type="application/zip", Content_Disposition=f'attachment; filename="caso-{c["id"]}.zip"')  # sin el largo: todavía no se sabe
            empaquetar(self.wfile, c, camaras)
        except Exception as x:  # ya empezó a salir: no se puede contestar otra cosa
            print("caso:", type(x).__name__, x, file=sys.stderr, flush=True)
        finally:
            bajando.release()

    def permitido(self, ruta):
        """El único lugar que decide qué puede cada uno, en GET y en POST. Si no puede, ya contesta."""
        if manda() or ruta in MIRAR[self.command] or self.command == "GET" and (MIRAR_MOTOR.fullmatch(ruta) or APP.fullmatch(ruta)):
            return True
        if ruta.startswith("/api/") or ruta in DE_DATOS:
            self.responder(json.dumps({"error": "Tu usuario puede mirar, pero no hacer esto."}), 403, "application/json")
        else:
            self.responder(cartel("Sin permiso", "Tu usuario puede mirar, pero no entrar acá ni hacer cambios. Si lo necesitás, pedíselo a quien administra las cámaras.", '<a class="boton" href="/">Ir a las cámaras</a>'), 403)
        return False

    def do_GET(self):
        ruta, q = self.ruta()
        if ruta in ESTATICOS:
            return self.un_fijo(ruta, q)
        usuario = ingreso.quien_es(self.sesion())
        if ruta == "/login":
            return self.ir("/") if usuario else self.responder(paginas.ingreso(q.get("a", "")))
        if not usuario:
            if ruta.startswith("/api/") or ruta in DE_DATOS:
                return self.responder("Hay que ingresar", 401, "text/plain")
            return self.ir("/login?" + urlencode({"a": self.path if self.server.server_port != 8972 else "/avisos" + self.path}))
        acceso.permiso = ingreso.permiso_de(usuario)
        try:
            if self.permitido(ruta):
                self.pagina(ruta, q, usuario)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass  # cerraron la página
        except OSError as x:
            print("web:", ruta, x, file=sys.stderr, flush=True)
            self.responder(cartel("Un momento", "El sistema se está iniciando. Volvé a cargar la página en un minuto."), 503)

    def pagina(self, ruta, q, usuario):
        if ruta == "/api/ws":
            return self.en_vivo(q.get("src", ""))
        if ruta.startswith("/api/"):
            return self.pasar()
        if ruta == "/datos":
            return self.responder(json.dumps(datos_camaras()), tipo="application/json")
        if ruta == "/clip":
            return self.video(q)
        if ruta == "/casos/bajar":
            return self.bajar_caso(q)
        if ruta == "/video-rtc.js":
            return self.un_fijo(ruta, q)
        if m := APP.fullmatch(ruta):
            try:
                with open("/datos/app/" + m[1], "rb") as f:
                    return self.responder(f.read(), tipo="application/json" if m[1].endswith("json") else "application/vnd.android.package-archive")
            except FileNotFoundError:
                return self.responder("Todavía no hay", 404, "text/plain")
        if ruta in ("/avisos/rondas/datos", "/avisos/rondas/imagen"):
            camara, momento = q.get("camara", ""), q.get("momento", "")
            if camara not in ronda.CAMARAS or momento not in ("", *ronda.MOMENTOS):
                return self.responder("No existe esa cámara", 404)
            if ruta.endswith("datos"):
                return self.responder(json.dumps(datos_ronda(camara)), tipo="application/json")
            try:
                with open(f"{ronda.DATOS}/ronda/{camara}/{momento}/panorama.jpg", "rb") as f:
                    return self.responder(f.read(), tipo="image/jpeg")
            except FileNotFoundError:
                return self.responder("Todavía no hay imagen", 404)
        if ruta == "/avisos/nuevos":
            return self.nuevos(q.get("n", ""))
        if ruta == "/avisos/perfil/copia":
            return self.responder(json.dumps(copia()[1], ensure_ascii=False), tipo="application/json")
        if ruta == "/avisos/zonas/datos":
            camara = q.get("camara", "")
            if camara not in paginas.titulos():
                return self.responder("No existe esa cámara", 404)
            gira = en_entorno(camara)
            return self.responder(json.dumps({"lugares": (p := pisos.leer())["lugares"], "pintura": pisos.plegar(p["pintado"].get(camara, "." * pisos.ANCHO * pisos.ALTO)), "colores": pisos.COLORES, "reglas": pisos.REGLAS, "demoras": pisos.DEMORAS, "niveles": pisos.NIVELES, "voces": pisos.VOCES, "modos": pisos.EN_MODO, "porRegla": pisos.POR_REGLA, "gira": gira, "casa": datos_ronda(camara)["casa"]["x"] if gira else 0, "dos": ronda.CAMARAS[camara.removesuffix("_fija")]["dos_lentes"],
                                              "gente": paginas.motor("donde/" + camara, espera=8), "hay": not gira or bool(datos_ronda(camara)["sacada"])}), tipo="application/json")
        if ruta == "/avisos/ia/objetos":
            camara = q.get("camara", "")
            if camara.removesuffix("_fija") not in ronda.CAMARAS:
                return self.responder("No existe esa cámara", 404)
            with urlopen(f"http://ronda:8080/objetos/{camara}", timeout=15) as r:
                return self.responder(r.read(), tipo="application/json")
        if ruta == "/":
            return self.responder(paginas.camaras_en_vivo(q, modo(leer(), time.time()) if leer()["activo"] else "", leer().get("modo_hasta")))
        if ruta in paginas.PAGINAS:
            return self.responder(paginas.PAGINAS[ruta](q))
        if ruta in ensenar.PAGINAS:
            return self.responder(ensenar.PAGINAS[ruta](q))
        if ruta == "/avisos/navegador":
            return self.responder(pagina_navegador(usuario, "Listo. Este aparato ya recibe avisos. Podés mandarte una prueba." if q.get("hecho") == "anotar" else ""))
        if ruta == "/avisos/buscados":
            return self.responder(pagina_buscados(q.get("texto", "")[:100]))
        if ruta == "/personas":
            return self.responder(paginas.personas(ingreso.personas(), usuario, q.get("quitar", "")))
        propias = {"/avisos/": lambda: pagina(leer()), "/avisos": lambda: pagina(leer()), "/avisos/grabacion": pagina_grabacion, "/avisos/presencia": pagina_presencia, "/avisos/perfil": pagina_perfil, "/avisos/presencia/telefono": lambda: cartel("Configurar este teléfono", "Se hace desde la aplicación AIcam, versión 1.3 o más nueva, en el teléfono de cada uno. Si ya la tenés, cerrala y volvé a abrirla para que se actualice.", '<a class="boton" href="/cuenta">Ir a Cuenta</a>'), "/avisos/rondas": pagina_rondas, "/avisos/zonas": pagina_zonas, "/avisos/ia": pagina_ia, "/avisos/ignorado": pagina_ignorado, "/avisos/caras": pagina_caras, "/cuenta": lambda: paginas.cuenta(usuario, app="AIcamApp/" in self.headers.get("User-Agent", ""))}
        if ruta in propias:
            return self.responder(propias[ruta]())
        self.responder(cartel("No existe", "Esa página no existe.", '<a class="boton" href="/">Ir a las cámaras</a>'), 404)

    def ajeno(self):
        """Si el pedido lo manda otra página web y no esta."""
        origen = self.headers.get("Origin")
        return self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin") or bool(origen) and urlsplit(origen).netloc != self.headers.get("Host")

    def do_POST(self):
        ruta, q = self.ruta()
        if self.ajeno():
            return self.responder("No permitido", 403)
        usuario, largo = ingreso.quien_es(self.sesion()), int(self.headers.get("Content-Length") or 0)
        if ruta != "/login" and not usuario:
            return self.responder("Hay que ingresar", 401, "text/plain")
        acceso.permiso = ingreso.permiso_de(usuario)
        if not 0 <= largo <= (25_000_000 if ruta.startswith("/api/faces/") and manda() else 1_000_000 if (ruta.startswith("/api/hablar/") or ruta == "/avisos/perfil") and manda() else 20000):
            return self.responder("Demasiado grande", 413)
        cuerpo = self.rfile.read(largo)
        if ruta != "/login":
            if ingreso.quien_es(self.sesion()) != usuario:  # de nuevo: el cuerpo puede tardar, y mientras tanto quitarle el permiso
                return self.responder("Hay que ingresar", 401, "text/plain")
            acceso.permiso = ingreso.permiso_de(usuario)
            if not self.permitido(ruta):
                return
        telefono = next((n for n, c in ronda.CAMARAS.items() if c.get("telefono")), None)
        if ruta == "/telefono/video" and telefono:
            return self.telefono(telefono)
        if ruta.startswith("/api/"):
            if not ruta.startswith(("/api/faces/", "/api/mover/", "/api/hablar/")):
                return self.responder("No existe", 404)
            try:
                return self.pasar("POST", cuerpo)
            except OSError:
                return self.responder("{}", 503, "application/json")
        f = parse_qs(cuerpo.decode("utf-8", "replace"))
        uno = lambda k: f.get(k, [""])[0]
        if ruta == "/login":
            s = ingreso.entrar(uno("usuario").strip(), uno("clave"), self.desde())
            if s:
                return self.ir(ingreso.adonde(uno("a")), s)
            return self.responder(paginas.ingreso(uno("a"), "El usuario o la clave no son correctos." if s is None else "Hubo muchos intentos fallados. Esperá un rato y probá de nuevo."), 401 if s is None else 429)
        if ruta == "/" and uno("modo") in paginas.MODOS:
            guardar(con_modo(leer(), uno("modo"), time.time(), True))
            return self.ir("/?hecho=modo")
        if ruta == "/telefono" and uno("accion") in ("prender", "apagar"):
            if not telefono:
                return self.responder("No hay lugar para un teléfono", 404, "text/plain")
            ronda.escribir_json(TELEFONOS, {telefono: uno("accion") == "prender"})
            return self.responder(json.dumps({"camara": telefono}), tipo="application/json")
        if ruta == "/cuenta":
            return self.guardar_cuenta(uno, usuario)
        if ruta == "/personas":
            return self.guardar_personas(uno, usuario)
        if ruta in ("/historial", "/historial/ver", "/grabaciones", "/guardados", "/casos", "/casos/ver", *ensenar.PAGINAS):
            try:
                return self.ir((ensenar if ruta in ensenar.PAGINAS else paginas).pedido(ruta, q, uno))
            except (ValueError, IndexError, StopIteration, OSError) as x:
                print("web:", ruta, type(x).__name__, x, file=sys.stderr, flush=True)
                return self.responder(cartel("No se pudo", str(x) + " Volvé a la página anterior y probá de nuevo." if isinstance(x, paginas.Falta) else "No se guardó el cambio. Volvé a cargar la página y probá de nuevo."), 400)
        if ruta == "/avisos/navegador":
            if uno("accion") == "anotar":
                try:
                    navegador.anotar(usuario, navegador.revisar(uno("sub")), self.headers.get("User-Agent", ""))
                    if not ingreso.quien_es(self.sesion()):  # la quitaron justo ahora: que no le quede un aparato anotado
                        navegador.quitar_de(usuario)
                    return self.responder("{}", tipo="application/json")
                except ValueError as x:
                    return self.responder(json.dumps({"error": str(x)}), 400, "application/json")
            if uno("id") not in aparatos(usuario):
                return self.responder(pagina_navegador(usuario, "Ese aparato no está en tu lista."), 404)
            if uno("accion") == "quitar":
                navegador.quitar(uno("id"))
                return self.responder(pagina_navegador(usuario, "Listo, ese aparato ya no recibe avisos."))
            llego = navegador.mandar("Prueba de las cámaras", "Los avisos funcionan.", solo=uno("id"))
            return self.responder(pagina_navegador(usuario, "Mandé la prueba. Tiene que llegar en unos segundos." if llego else "No se pudo mandar la prueba. Si sigue pasando, quitá el aparato y anotalo de nuevo."))
        if ruta == "/avisos/buscados":
            try:
                return self.responder(pagina_buscados(mensaje=guardar_buscado(uno)))
            except ValueError as x:
                return self.responder(pagina_buscados(uno("texto"), f"No se guardó. {x}", True), 400)
        if ruta not in ("/avisos/", "/avisos", "/avisos/grabacion", "/avisos/presencia", "/avisos/perfil", "/avisos/rondas", "/avisos/zonas", "/avisos/ignorado"):
            return self.responder("No existe", 404)
        if ruta == "/avisos/presencia":
            try:
                guardar_presencia(f)
                return self.responder(pagina_presencia("Cambios guardados."))
            except ValueError as x:
                return self.responder(pagina_presencia(f"No se guardó. {x}", True), 400)
        if ruta == "/avisos/perfil":
            try:
                restaurar(json.loads(cuerpo))
                return self.responder("{}", tipo="application/json")
            except ValueError as x:
                return self.responder(json.dumps({"error": "Esa copia está dañada. No se cambió nada." if isinstance(x, json.JSONDecodeError) else str(x)}), 400, "application/json")
        if ruta == "/avisos/grabacion":
            try:
                nuevos = ajustes_nuevos(f)
                with candado:
                    ronda.escribir_json(AJUSTES, {**ronda.leer_json(AJUSTES, {}), **nuevos})  # sin pisar lo que se elige en otras páginas
                return self.responder(pagina_grabacion("Cambios guardados."))
            except ValueError as x:
                return self.responder(pagina_grabacion(f"No se guardó. {x}", True), 400)
        if ruta == "/avisos/ignorado":
            titulo = paginas.titulos().get(uno("camara"))
            if not titulo:
                return self.responder(pagina_ignorado("No existe esa cámara. No se cambió nada."), 400)
            with candado:
                a = ronda.leer_json(AJUSTES, {})
                ronda.escribir_json(AJUSTES, {**a, "atentas": sorted({*a.get("atentas", [])} - {uno("camara")} | ({uno("camara")} if "usa" not in f else set()))})
            return self.responder(pagina_ignorado(f"Listo. {titulo} {'ignora el movimiento de siempre' if 'usa' in f else 'ahora atiende todo el movimiento'}. Tarda unos segundos en notarse."))
        if ruta == "/avisos/zonas":
            try:
                if uno("camara") not in paginas.titulos():
                    raise ValueError("No existe esa cámara.")
                lugares, celdas = pisos.revisar(uno("lugares"), uno("pintura"))
                with candado:
                    pisos.guardar(uno("camara"), lugares, celdas)
                return self.responder("{}", tipo="application/json")
            except ValueError as x:
                return self.responder(json.dumps({"error": str(x)}), 400, "application/json")
        c = leer()
        if ruta == "/avisos/rondas":
            camara = uno("camara")
            try:
                if camara not in ronda.CAMARAS:
                    raise ValueError("No existe esa cámara.")
                d = f"{ronda.DATOS}/ronda/{camara}/"
                if uno("accion") == "panorama":
                    ronda.escribir_json(d + "pedido", time.time())
                elif uno("accion") == "apuntar":
                    ronda.escribir_json(d + "casa.json", centro(uno("x"), uno("y")))
                else:
                    ronda.escribir_json(d + "areas.json", revisar_areas(uno("areas")))
                return self.responder("{}", tipo="application/json")
            except ValueError as x:
                return self.responder(json.dumps({"error": str(x)}), 400, "application/json")
        try:
            if uno("accion") == "probar":
                mandar(c, "Prueba de las cámaras", "Los avisos funcionan.")
                return self.responder(pagina(c, "Mandé un aviso de prueba."))
            c = desde_formulario(f, c)
            guardar(c)
            self.responder(pagina(c, "Cambios guardados."))
        except ValueError as x:
            self.responder(pagina(c, f"No se guardó. {x}", True), 400)
        except OSError as x:
            self.responder(pagina(c, f"No se pudo. {x}", True), 502)

    def guardar_cuenta(self, uno, usuario):
        if uno("accion") == "salir":
            ingreso.salir(self.sesion())
            return self.ir("/login", "")
        if uno("accion") == "salir-otras":
            ingreso.salir(usuario=usuario, menos=self.sesion())
            return self.responder(paginas.cuenta(usuario, "Listo. Solo queda abierta esta sesión."))
        s = ingreso.entrar(usuario, uno("actual"), self.desde())  # con el mismo freno que el ingreso
        if not s:
            return self.responder(paginas.cuenta(usuario, "La clave actual no es correcta." if s is None else "Hubo muchos intentos fallados. Esperá un rato.", True), 400)
        ingreso.salir(s)
        try:
            ingreso.cambiar(usuario, uno("nueva"), self.sesion())
        except ValueError as x:
            return self.responder(paginas.cuenta(usuario, str(x), True), 400)
        ingreso.salir(usuario=usuario, menos=self.sesion())
        self.responder(paginas.cuenta(usuario, "Clave cambiada."))

    def guardar_personas(self, uno, usuario):
        accion, otra = uno("accion"), uno("usuario").strip()
        try:
            clave = ingreso.administrar(usuario, accion, otra, uno("permiso"))
        except ValueError as x:
            return self.responder(paginas.personas(ingreso.personas(), usuario, mensaje=f"No se hizo. {x}", mal=True, nombre=otra[:30] if accion == "agregar" else ""), 400)
        if accion == "quitar":
            navegador.quitar_de(otra)
        listo = {"agregar": f"Listo, {otra} ya puede entrar. Su clave está acá abajo.", "clave": f"Listo, {otra} tiene una clave nueva, acá abajo. La anterior ya no sirve.",
                 "permiso": f"Listo, cambió el permiso de {otra}.", "quitar": f"Listo, {otra} ya no puede entrar."}[accion]
        self.responder(paginas.personas(ingreso.personas(), usuario, mensaje=listo, clave=clave and (otra, clave)))

    def log_message(self, *a):
        pass


def probar_atrasados():
    """Se corta internet, pasa una persona, y vuelve: hay que contarlo una sola vez."""
    import tempfile
    g, d = globals(), time.time()
    ev = lambda i, fin, **k: {"id": i, "camera": "a", "label": "person", "start_time": fin - 20, "end_time": fin, "data": {"top_score": .9}, **k}
    todas = [ev("antes", d - 1500), ev("uno", d - 700), ev("dos", d - 600), ev("descartada", d - 650)]
    salio, vueltas, antes = [], [], {k: g[k] for k in ("CAIDAS", "pedir_eventos", "mandar", "leer", "cuidar_camaras", "avisar_lugares", "leer_buscados", "time", "DIRECCION")} | {"o": opinion.ARCHIVO, "a": aprender.ARCHIVO, "m": paginas.motor}

    class Reloj:
        time = staticmethod(time.time)

        def sleep(_):
            vueltas.append(len(salio))
            if len(vueltas) == 5:
                raise SystemExit

    def mandar(c, *a):
        if len(vueltas) < 2:
            raise OSError("sin internet")
        salio.append(a)

    with tempfile.TemporaryDirectory() as tmp:
        opinion.ARCHIVO, aprender.ARCHIVO, paginas.motor = tmp + "/o.json", tmp + "/a.db", lambda *a, **k: {"camaras": {}}
        ronda.escribir_json(opinion.ARCHIVO, {"descartada": {"persona": False}})
        ronda.escribir_json(tmp + "/c.json", {"al_dia": d - 1000})
        g.update(CAIDAS=tmp + "/c.json", mandar=mandar, time=Reloj, cuidar_camaras=lambda *a: None, avisar_lugares=lambda *a: None, leer_buscados=lambda: {},
                 leer=lambda: {**INICIAL, "modo": "afuera", "sonidos": []}, pedir_eventos=lambda **k: [e for e in todas if e["start_time"] > k.get("after", d)])
        try:
            vigilar()
        except SystemExit:
            pass
        finally:
            opinion.ARCHIVO, aprender.ARCHIVO, paginas.motor = antes.pop("o"), antes.pop("a"), antes.pop("m")
            g.update(antes)
    assert vueltas == [0, 0, 1, 1, 1] and salio[0][0] == "Mientras no se podía avisar" and "2 detecciones" in salio[0][1] and salio[0][2] == "/historial", (vueltas, salio)
    pedidos, real = [], (g["urlopen"], navegador.mandar)
    g.update(urlopen=lambda r, **k: pedidos.append(json.loads(r.data)) or __import__("io").BytesIO(), DIRECCION="https://x.example")
    navegador.mandar = lambda *a, **k: 0
    mandar_ = antes["mandar"]
    mandar_({"canal": "x"}, "a", "b", "/historial/ver?id=1")
    g["DIRECCION"] = ""
    mandar_({"canal": "x"}, "a", "b")
    g["urlopen"], navegador.mandar = real
    g["DIRECCION"] = antes["DIRECCION"]
    assert pedidos[0]["click"] == "https://x.example/historial/ver?id=1" and "click" not in pedidos[1]


def probar_caidas():
    import tempfile
    global CAIDAS, mandar
    real, mandados, anda, c = (CAIDAS, mandar, dict(ronda.CAMARAS)), [], [True], {**INICIAL, "canal": "x"}

    def mandar(c, *a):
        if not anda[0]:
            raise OSError("sin red")
        mandados.append(a)

    ronda.CAMARAS.update({f"camara{k}": {"titulo": f"Cámara {k}", "avisa": k != 1} for k in range(1, 5)})
    nombres, hora = ("camara1", "camara2", "camara2_fija", "camara3", "camara4"), datetime(2026, 12, 29, 14, 0).timestamp()

    def pasan(s, minutos, *mal, motor=True, c=c, campo="bien"):
        """Simula ese rato, de a 5 segundos. Devuelve los textos que se mandaron."""
        mandados.clear()
        for _ in range(round(minutos * 12)):
            s["ya"] = s.get("ya", hora) + 5
            try:
                cuidar_camaras(s, c, {n: {"bien": True, "graba": True, **({campo: False} if n in mal else {})} for n in nombres} if motor else None, s["ya"])
            except OSError:
                pass
        return [t for _, t in mandados]

    with tempfile.TemporaryDirectory() as tmp:
        CAIDAS = tmp + "/caidas.json"
        reiniciar = lambda s: {**ronda.leer_json(CAIDAS), "ya": s["ya"]}
        s = {}
        assert pasan(s, 60, "camara3") == [] and pasan(s, 4.5, "camara1", "camara3") == [] and pasan(s, 5, "camara3") == []  # al estrenar, la que ya estaba caída no avisa; una caída corta tampoco
        assert pasan(s, 60, "camara1", "camara3", campo="graba") == ["Cámara 1 dejó de grabar desde las 15:09. Puede ser la luz, la red o la cámara."]
        s = reiniciar(s)
        assert pasan(s, 10, "camara1", "camara3") == [] and pasan(s, 1.5, "camara3") == [] and pasan(s, 3, "camara1", "camara3") == []  # reiniciar no repite; volver un ratito no cuenta
        assert pasan(s, 10, "camara3") == ["Cámara 1 volvió; estuvo sin grabar 1 hora y 15 minutos."]
        assert pasan(s, 10, "camara4", "camara3") == [] and len(pasan(s, 10, "camara2_fija", "camara3")) == 1 and len(pasan(s, 10, "camara2", "camara2_fija", "camara3")) == 0  # la del laboratorio nunca; dos lentes, un aviso
        assert pasan(s, 10) == ["Cámara 2 volvió; estuvo sin grabar 20 minutos."]  # y la 3, que se conectó recién, no dice nada
        pasan(s, .5, "camara1")
        assert pasan(s, 10, "camara1", "camara2", "camara3") == [f"Cámara 1 y Cámara 2 y Cámara 3 dejaron de grabar desde las {datetime.fromtimestamp(s['camaras']['camara1']['visto']):%H:%M}. Puede ser la luz, la red o la cámara."]
        assert len(pasan(s, 10)) == 1
        d = {"camaras": {"tel": {"visto": 5, "mal": 0, "bien": None, "avisada": False}}}
        cuidar_camaras(d, c, {"tel": {"bien": False, "graba": False, "apagada": True}}, 10)
        assert "tel" not in d["camaras"]  # apagado a propósito: no es una caída
        assert pasan(s, 4, motor=False) == [] and pasan(s, 2, "camara1", "camara2") == [] and pasan(s, 5) == []  # reinicio normal
        assert [len(pasan(s, 30, motor=False)), mandados[0][0]] == [1, "El sistema de cámaras no responde"] and pasan(s, 10) == ["Estuvo sin responder 30 minutos."]
        anda[0] = False
        assert pasan(s, 8, "camara1") == [] and pasan(s, 5) == []
        s, anda[0] = reiniciar(s), True
        assert [t[:16] for t in pasan(s, 5)] == ["Cámara 1 dejó de", "Cámara 1 volvió;"]  # sin internet: llegan los dos cuando se puede, una vez
        s["ya"] += 86400  # se cayó con este programa apagado
        assert pasan(s, 4, "camara1") == [] and "desde el 29/12 a las" in pasan(s, 5, "camara1")[0]
        pasan(s, 10)
        for apagado in ({"caidas": False}, {"activo": False}, {"modo": "casa"}):
            assert pasan(s, 10, "camara1", c={**c, **apagado}) == [] and len(pasan(s, 1, "camara1")) == 1 and len(pasan(s, 5)) == 1, apagado
    ronda.CAMARAS.clear(), ronda.CAMARAS.update(real[2])
    CAIDAS, mandar = real[:2]


def probar_modo_solo():
    x, g, salio = time.time(), globals(), []
    guardada, antes = {**INICIAL, "canal": "x", "aparte": ["lejos"]}, {k: g[k] for k in ("leer", "guardar", "mandar")}
    sesiones, ingreso.leer = ingreso.leer, lambda que: {"t": 1}
    g.update(leer=lambda: dict(guardada), guardar=lambda c: (guardada.clear(), guardada.update(c)), mandar=lambda c, *a: salio.append(a[0]))
    try:
        presencia.cambiar(True, "afuera", {"ana": "Ana_Paz"})
        presencia.anotar("t", "ana", "si", x)
        e = {"label": "person", "sub_label": "Ana_Paz", "camera": "lejos", "end_time": None}
        assert modo(modo_solo(leer(), [e, {**e, "camera": "a", "descartada": True}], x + 5), x + 5) == "horario" and not salio  # la vio una cámara que no es de la casa
        assert modo(modo_solo(leer(), [{**e, "camera": "a"}], x + 6), x + 6) == "casa" == guardada["modo"] and salio == ["Modo: Estoy en casa"]
        presencia.anotar("t", "ana", "no", x + 100)
        modo_solo(leer(), [], x + 150), modo_solo(leer(), [], x + 221), modo_solo(leer(), [], x + 230)
        assert salio[1:] == ["Modo: Me voy"] and guardada["modo"] == "afuera" and guardada["canal"] == "x"
        ingreso.leer = lambda que: {}
        modo_solo(leer(), [], x + 240)
        assert not presencia.leer()["telefonos"]
    finally:
        g.update(antes)
        ingreso.leer = sesiones
        presencia.vistas.clear(), presencia.cambiar(False, "afuera", {})


def probar():
    import tempfile
    aparte = tempfile.TemporaryDirectory()
    presencia.ARCHIVO = aparte.name + "/p.json"  # nunca la de verdad
    r = donde_ignora({"total": .3, "partes": [[.9, .2, 0], [.6, 0, 0], [0, 0, .01]]})
    assert r == "Ignora el 30 % de la imagen. Arriba a la izquierda, casi todo; a la izquierda, la mayor parte; arriba en el centro, una parte; abajo a la derecha, muy poco.", r
    assert "se acaba de mover" in donde_ignora(None) and "No ignora nada" in donde_ignora({"total": 0, "partes": []})
    acceso.permiso = "todo"
    assert centro("0.5", "1") == {"x": .5, "y": 1}
    for malo in (("nan", "0"), ("2", "0"), ("", "0")):
        try:
            centro(*malo)
            raise AssertionError(malo)
        except ValueError:
            pass
    c = json.loads(json.dumps(INICIAL))
    t = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M")  # 2026-12-21 es lunes
    assert en_horario(c, t("2026-12-21 07:00")) and not en_horario(c, t("2026-12-21 18:00"))
    assert en_horario(c, t("2026-12-26 12:59")) and not en_horario(c, t("2026-12-26 13:00"))
    assert not en_horario(c, t("2026-12-27 10:00"))
    c["dias"][0] = {"abierto": True, "desde": "22:00", "hasta": "06:00"}
    c["dias"][1]["abierto"] = False
    assert en_horario(c, t("2026-12-21 23:00")) and en_horario(c, t("2026-12-22 05:59")) and not en_horario(c, t("2026-12-22 06:00"))
    d = t("2026-12-27 10:00").timestamp()
    assert en_horario({**c, "modo": "casa", "modo_hasta": d + 1}, t("2026-12-27 10:00")) and not en_horario({**c, "modo": "casa", "modo_hasta": d}, t("2026-12-27 10:00"))
    assert not en_horario({**c, "modo": "afuera"}, t("2026-12-21 23:00")) and modo(c, d) == "horario"
    e = {"camera": "lejos_fija", "start_time": d - 5, "end_time": None, "data": {"top_score": 0.8}}  # domingo a las 10: fuera de horario
    assert not merece_aviso({**c, "modo": "casa", "modo_hasta": d + 9}, e, d) and merece_aviso({**c, "modo": "casa", "modo_hasta": d + 9, "aparte": ["lejos"]}, e, d)
    c_ = con_modo({"modo_manual": 5, "canal": "x"}, "casa", 100, True)
    assert c_ == {"canal": "x", "modo": "casa", "modo_desde": 100, "modo_hasta": 100 + 12 * 3600} and con_modo(c_, "afuera", 200, True) == {"canal": "x", "modo": "afuera", "modo_desde": 200, "modo_manual": 200} and con_modo({"modo_manual": 5}, "afuera", 9)["modo_manual"] == 5
    probar_modo_solo()
    e = {"camera": "a", "start_time": d - 5, "end_time": None, "data": {"top_score": 0.8}}
    ronda.CAMARAS["muda"] = {"avisa": False}
    assert not merece_aviso(c, {**e, "camera": "muda"}, d) and not sonidos_que_avisan({**c, "sonidos": ["grito"]}, [{**e, "id": "s", "camera": "muda", "label": "grito"}], {}, {}, d)
    del ronda.CAMARAS["muda"]
    assert merece_aviso(c, e, d) and not merece_aviso(c, {**e, "start_time": d - 1}, d)
    assert merece_aviso(c, {**e, "avisa": True}, d) and not merece_aviso(c, {**e, "avisa": False}, d)
    assert not merece_aviso(c, {**e, "avisa": None}, d) and merece_aviso(c, {**e, "avisa": None}, d + 11) and merece_aviso(c, {**e, "avisa": None, "end_time": d}, d + 1)
    assert not merece_aviso(c, {**e, "data": {"top_score": 0.6}}, d) and not merece_aviso({**c, "activo": False}, e, d)
    dentro, si = {**e, "id": "p", "label": "person", "camera": "a_fija", "zonas": ["Vereda", "Patio"], "avisa": False, "descartada": False}, {"p": {"persona": True}}
    base = pisos.TODOS
    piso = lambda regla, **k: {"lugares": [*map(pisos.completar, [{"nombre": "Vereda", "regla": "siempre", **base}, {"nombre": "Patio", "regla": regla, **base, **k}])], "pintado": {}}
    va = lambda regla="nunca", c=c, e=dentro, o=si, **k: [t for t, *_ in por_lugares(c, e, o, piso(regla, **k), d)]  # d es domingo a las 10
    assert va() == va(c={**c, "modo": "casa"}) == ["Persona en Patio"] and not va("siempre") and not va("horario") and va("horario", hasta="09:00") == va("horario", dias=[True] * 6 + [False]) == ["Persona en Patio"]
    assert not va("horario", c={**c, "modo": "casa"}, hasta="09:00") and va("horario", c={**c, "modo": "afuera"}) and not va("horario", desde="22:00", hasta="10:30") and va("horario", desde="22:00", hasta="09:30")
    assert not any((va(o={}), va(o={"p": {"persona": False}}), va(e={**dentro, "zonas": []}), va(c={**c, "activo": False}), va(e={**dentro, "descartada": True})))
    mucho, ana = {**dentro, "estuvo": {"Patio": 60, "Vereda": 500}}, {**dentro, "sub_label": "Ana"}
    assert va("siempre", e=mucho, demora=60, c={**c, "modo": "casa"}) == ["Alguien se quedó más de 1 minuto en Patio"] and not va("siempre", e=mucho, demora=120) and va(e=mucho, demora=60) == ["Persona en Patio"] and not va("siempre", e=mucho, demora=60, o={})
    assert va(e=ana) and not va(e=ana, conocidos=True) and not va("siempre", e={**mucho, "sub_label": "Ana"}, demora=60, conocidos=True)
    assert not va(conocidos=True) and va(conocidos=True, e={**dentro, "start_time": d - 10}) and va(conocidos=True, e={**dentro, "end_time": d})  # espera por si se reconoce la cara
    auto, casa, afuera = {**mucho, "label": "car"}, {**c, "modo": "casa"}, {**c, "modo": "afuera"}
    for regla in pisos.REGLAS:  # cada lugar elige qué hace en cada modo
        assert not va(regla, c=casa, casa="no", e=mucho, demora=60) and not va(regla, c=afuera, afuera="no") and not va(regla, c=casa, casa="no", e=auto, autos=60)
        assert va(regla, c=casa, casa="avisar") == va(regla, c=afuera, afuera="avisar") == ["Persona en Patio"]
        assert all(va(regla, c=m, casa="igual", afuera="igual", hasta=h) == va(regla, casa="no", afuera="no", hasta=h) for m in (casa, afuera) for h in ("09:00", "20:00"))  # d es a las 10
        assert va(regla, c={**casa, "aparte": ["a"]}, casa="no", hasta="09:00") == va(regla, hasta="09:00")  # las que no son de la casa siguen los horarios
    assert va("siempre", e=auto, autos=60, o={}) == ["Auto detenido más de 1 minuto en Patio"] and not va("nunca", e=auto) and not va(e=auto, autos=120) and not va(e={**auto, "descartada": True}, autos=60) and va(e={**auto, "label": "motorcycle"}, autos=30) == ["Moto detenida más de 30 segundos en Patio"]
    pide, ve = opinion.pedir, opinion.mirada.mirar
    opinion.pedir = lambda r: b""
    for r, es in ((None, True), ([], False), ([("car", .3, [0, 0, 1, 1])], True), ([("person", .9, [0, 0, 1, 1])], False)):
        opinion.mirada.mirar = lambda _: r
        assert hay_vehiculo({**auto, "caja": [0, 0, 1, 1]}) == es, r
    opinion.pedir, opinion.mirada.mirar = pide, ve
    global mandar
    real, salio, av, ul = mandar, [], {"p": d}, {"a": d}  # ya se avisó por el horario general
    leer_piso, pisos.leer, mandar = pisos.leer, lambda: piso("nunca"), lambda c, *x: salio.append(x)
    for cuando, id in ((d, "p"), (d + 60, "p"), (d + 60, "q"), (d + 601, "q")):
        avisar_lugares_pintados({**c, "pausa": 10}, [{**dentro, "id": id}], av, ul, {id: {"persona": True}}, cuando)
    lleno, pedir_ = [], pedir_eventos
    import tempfile
    dijo, advertir_, av_, ul_ = [], advertir, {}, {}
    globals()["advertir"], ronda.CAMARAS["a"] = lambda *x: dijo.append(x), {"habla": True}
    pisos.leer = lambda: {"lugares": [*map(pisos.completar, [{"nombre": "Vereda", **base, "regla": "nunca"}, {"nombre": "Patio", **base, "regla": "nunca", "voz": "privado"}])]}
    mandar = lambda c, *x: None
    for id, zonas, habla, suena in (("x", ["Vereda"], True, 0), ("x", ["Vereda", "Patio"], True, 1), ("x", ["Vereda", "Patio"], True, 1), ("y", ["Patio"], False, 1)):
        ronda.CAMARAS["a"]["habla"] = habla
        avisar_lugares_pintados({**c, "pausa": 0}, [{**dentro, "id": id, "zonas": zonas}], av_, ul_, {id: {"persona": True}}, d)
        time.sleep(.05)
        assert dijo == [("a", "privado")] * suena, (id, zonas, dijo)
    globals()["advertir"] = advertir_
    del ronda.CAMARAS["a"]
    carpeta, base_ = tempfile.TemporaryDirectory(), aprender.ARCHIVO
    aprender.ARCHIVO = carpeta.name + "/a.db"
    pisos.leer = lambda: {"lugares": [*map(pisos.completar, [{"nombre": "Vereda", **base, "regla": "nunca", "nivel": "silencioso"}, {"nombre": "Patio", **base, "regla": "nunca", "nivel": "confirmar"}])]}
    mandar, av2, ul2 = lambda c, *x: lleno.append(x), {}, {}
    for zonas, cuando in ((["Vereda"], d), (["Vereda"], d + 5), (["Vereda", "Patio"], d + 10), (["Vereda", "Patio"], d + 15)):
        avisar_lugares_pintados({**c, "pausa": 10}, [{**dentro, "zonas": zonas}], av2, ul2, si, cuando)
        assert ("p" in av2) == ("Patio" in zonas)  # el silencioso no calla al del horario general, ni al más fuerte
    assert [(x[0], x[3]) for x in lleno] == [("Persona en Vereda", "silencioso"), ("Persona en Patio", "confirmar")] and "confirmá" in lleno[1][1], lleno
    pisos.leer = lambda: {"lugares": [*map(pisos.completar, [{"nombre": "Vereda", **base, "regla": "nunca", "nivel": "confirmar"}, {"nombre": "Patio", **base, "regla": "nunca", "nivel": "normal"}])]}
    av3, ul3, van = {}, {}, len(lleno)
    for id, zonas, cuando in (("m", ["Vereda"], d), ("n", ["Vereda"], d + 30), ("n", ["Vereda", "Patio"], d + 60), ("o", ["Patio"], d + 90), ("o", ["Patio"], d + 700)):
        avisar_lugares_pintados({**c, "pausa": 10}, [{**dentro, "id": id, "zonas": zonas}], av3, ul3, {id: {"persona": True}}, cuando)
    assert [x[0] for x in lleno[van:]] == ["Persona en Vereda", "Persona en Patio", "Persona en Patio"], lleno[van:]  # el de un lugar, aunque sea más fuerte, no calla el de otro
    del lleno[van:]
    for id, confirma, suena in (("s", "", 1), ("t", "", 0), ("t", "n", 0), ("t", "s", 1), ("s", "", 0), ("t", "t", 0), ("u", "", 1)):  # confirmar termina la pausa de ese lugar; el mismo no vuelve a sonar
        aprender.confirmados += [confirma] * bool(confirma)
        avisar_lugares_pintados({**c, "pausa": 10}, [{**dentro, "id": id, "zonas": ["Vereda"]}], av3, ul3, {id: {"persona": True}}, d + 5000 + len(lleno))
        assert len(lleno) - van == suena and not aprender.confirmados, (id, confirma)
        del lleno[van:]
    aprender.hacer("DELETE FROM sin_confirmar WHERE id IN ('s', 't', 'u')")
    aprender.hacer("DELETE FROM sin_confirmar WHERE id = 'm'")
    globals()["pedir_eventos"] = lambda **k: [dentro]
    insistir(c, d + 60), insistir({**c, "activo": False}, d + 71), insistir(c, d + 71), insistir(c, d + 80)
    assert len(lleno) == 3 and lleno[2][0] == "Sin confirmar: Persona en Patio" and "Aviso 2 de 15" in lleno[2][1] and lleno[2][2] == ver_en({"id": "p"})
    [insistir(c, d + 71 + 60 * k) for k in range(1, 30)]
    assert len(lleno) == INSISTE + 1 and len(aprender.hacer("SELECT * FROM sin_confirmar")) == 1  # deja de sonar, pero queda en la portada
    aprender.hacer("UPDATE sin_confirmar SET veces = 1")
    globals()["pedir_eventos"] = lambda **k: [{**dentro, "descartada": True}]
    insistir(c, d + 5000)
    assert len(lleno) == INSISTE + 1 and not aprender.hacer("SELECT * FROM sin_confirmar")  # la marcaron como falsa
    globals()["pedir_eventos"], aprender.ARCHIVO, mandar = pedir_, base_, lambda c, *x: salio.append(x)
    pisos.leer = lambda: piso("siempre", autos=60)
    for id, cuando in (("r", d + 1300), ("r", d + 9000)):  # un auto avisa una sola vez aunque siga ahí
        avisar_lugares_pintados({**c, "pausa": 10}, [{**auto, "id": id}], av, ul, {}, cuando)
    assert salio.pop()[:2] == ("Auto detenido más de 1 minuto en Patio", "a. Pasó por: Vereda, después Patio. Apareció a las 09:59.") and len(salio) == 2, salio
    pisos.leer, mandar = leer_piso, real
    assert [x[0] for x in salio] == ["Persona en Patio"] * 2 and "Persona sin reconocer. a. Pasó por: Vereda, después Patio. Apareció a las 09:59." == salio[0][1] and "id=p" in salio[0][2] and "id=q" in salio[1][2], salio
    f = {"segundos": ["5"], "seguridad": ["80"], "pausa": ["0"]}
    for i in range(7):
        f |= {f"desde{i}": ["08:00"], f"hasta{i}": ["17:00"]}
    assert desde_formulario(f, c)["segundos"] == 5 and not desde_formulario(f, c)["activo"]
    assert desde_formulario({**f, "avisa-grito": ["on"]}, c)["sonidos"] == ["grito"]
    g = {"id": "s", "camera": "a_fija", "label": "grito", "start_time": d}
    cs, avisa = {**c, "sonidos": ["grito"], "pausa": 10}, lambda c, *a: len(sonidos_que_avisan(c, [g], *a))
    assert avisa(cs, {}, {}, d) and not avisa(cs, {"s": 1}, {}, d) and not avisa(cs, {}, {("a_fija", "grito"): d - 60}, d) and not avisa({**cs, "sonidos": []}, {}, {}, d) and not avisa({**cs, "activo": False}, {}, {}, d)
    for malo in ({"seguridad": ["200"]}, {"desde3": ["ayer"]}, {"abierto2": ["on"], "hasta2": ["08:00"]}):
        try:
            desde_formulario({**f, **malo}, c)
        except ValueError:
            continue
        raise AssertionError(malo)
    area = {"nombre": "Patio", "desde": .1, "hasta": .5, "arriba": 0, "abajo": .6}
    assert revisar_areas(json.dumps([{**area, "nombre": " Patio "}])) == [area]
    for malo in ("", "3", "[1]", '[{"nombre": "x", "desde": 0, "hasta": 1}]', *(json.dumps([{**area, **m}]) for m in ({"hasta": .1}, {"desde": float("nan")}, {"abajo": 0}, {"abajo": 1.1}))):
        try:
            revisar_areas(malo)
        except ValueError:
            continue
        raise AssertionError(malo)
    o = {"id": "a", "label": "person", "firme": True, "desde": 100}
    assert seguros([o], {"a": {"persona": True}}, 101) and not seguros([o], {"a": {"persona": False}}, 200) and not seguros([o], {}, 105) and not seguros([{**o, "firme": False}], {"a": {"persona": True}}, 200)
    assert seguros([{**o, "label": "dog"}], {}, 101)
    g = {"todo": "3", "movimiento": "7", "personas": "30", "sensibilidad": "10"}
    assert ajustes_nuevos({k: [v] for k, v in g.items()}) == {"todo": 3, "movimiento": 7, "personas": 30, "sensibilidad": 10, "caras": 0, "sonidos": 0, "otros": 0}
    assert ajustes_nuevos({**{k: [v] for k, v in g.items()}, "otros": ["on"]})["otros"] == 1
    assert not desde_formulario(f, c)["caidas"] and desde_formulario({**f, "caidas": ["on"]}, c)["caidas"]
    probar_caidas()
    probar_atrasados()
    assert [pedazo(x, 100) for x in (None, "bytes=0-", "bytes=10-19", "bytes=-5", "bytes=90-900", "bytes=-", "x")] == [None, (0, 99), (10, 19), (95, 99), (90, 99), None, None]
    import io, tempfile
    real = CLIPS, paginas.motor, globals()["urlopen"]
    with tempfile.TemporaryDirectory() as tmp:
        def motor(ruta, **k):
            if ruta.startswith("clip/rota"):
                raise HTTPError("", 503, "", {}, None)
            with open(f"{tmp}/{ruta[5]}.mp4", "wb") as f:
                f.write(ruta[5].encode() * 600000)
            return {"archivo": f"../../{ruta[5]}.mp4"}
        fotos = lambda u, **k: io.BytesIO(b"foto") if "1-a" in u else open("/no/existe")
        globals().update(CLIPS=tmp + "/", urlopen=fotos)
        paginas.motor = motor
        g = {"desde": d, "hasta": d + 60, "nombre": None, "evento": None}
        caso = {"nombre": '<script>"', "notas": "uno\ndos", "creado": d, "guardados": [{**g, "camara": "a", "evento": "1-a"}, {**g, "camara": "rota", "evento": "2-b"}, {**g, "camara": "b", "desde": 0}]}
        b = io.BytesIO()
        empaquetar(type("Caño", (), {"write": lambda s, x: b.write(x), "flush": lambda s: None})(), caso, {"a": "../../Patio: <1>", "rota": "Rota"})  # como la conexión: no se puede volver atrás
        with zipfile.ZipFile(b) as z:
            nombres, resumen = z.namelist(), z.read("resumen.txt").decode()
            assert z.testzip() is None and nombres[:2] == ["001 2026-12-27 10-00-00 Patio 1.jpg", "001 2026-12-27 10-00-00 Patio 1.mp4"] and len(nombres) == 4 and nombres[-1] == "resumen.txt", nombres
            assert z.read(nombres[0]) == b"foto" and z.read(nombres[1]) == b"a" * 600000 and z.read(nombres[2]) == b"b" * 600000 and all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())
        assert '<script>"' in resumen and "uno\ndos" in resumen and "enteros: 1 de 3." in resumen and "2. Video. Rota" in resumen and "Desde: domingo 27/12/2026, 10:00:00\nHasta: domingo 27/12/2026, 10:01:00" in resumen and resumen.count("NO SE PUDO") == 1 and not os.listdir(tmp)
    globals().update(CLIPS=real[0], urlopen=real[2])
    paginas.motor = real[1]
    real = buscar.BUSCADOS, buscar.preguntar, globals()["pedir_eventos"], globals()["mandar"]
    with tempfile.TemporaryDirectory() as tmp:
        buscar.BUSCADOS, mandados = tmp + "/b.json", []
        antes, aprender.ARCHIVO = aprender.ARCHIVO, tmp + "/a.db"
        buscar.preguntar = lambda ruta, *a, **k: [["x", .2], ["y", .1]] if ruta == "buscar" else [[d, next(iter(leer_buscados()), ""), "x"]]
        ev = {"id": "x", "camera": "a", "label": "car", "start_time": d, "descartada": False}
        globals().update(pedir_eventos=lambda **k: [ev], mandar=lambda c, *a: mandados.append(a))
        f = lambda **k: guardar_buscado(lambda n: k.get(n, ""))
        assert "coincidido con 1 detección." in f(accion="agregar", texto=" auto  <rojo> ", minimo="seguro") and "auto &lt;rojo&gt;" in pagina_buscados()
        av, ul = {}, {}
        buscar_y_avisar(c, av, ul, {}, d), buscar_y_avisar(c, av, ul, {}, d + 5)
        assert len(mandados) == 1 and "auto <rojo>" in mandados[0][1]
        ev["label"] = "backpack"
        buscar_y_avisar(c, {}, {}, {}, d)
        assert len(mandados) == 1  # los tipos nuevos no avisan
        ev.update(label="car", descartada=True)
        buscar_y_avisar(c, {}, {}, {}, d)
        assert len(mandados) == 1
        f(accion="quitar", id=next(iter(leer_buscados())))
        assert not leer_buscados()
        for malo in ({"texto": "a", "minimo": "seguro"}, {"texto": "auto", "minimo": "9"}):
            try:
                f(accion="agregar", **malo)
            except ValueError:
                continue
            raise AssertionError(malo)
        for avisa_, estados in (("", ["x"]), ("*", ["abierto"]), ("abierto", ["abierto", "cerrado"])):
            i = aprender.hacer("INSERT INTO lugares(nombre, camara, avisa) VALUES('Portón', 'a', ?) RETURNING id", avisa_)[0][0]
            [aprender.hacer("INSERT INTO cambios(lugar, estado, hora) VALUES(?,?,?)", i, x, d) for x in estados]
        mandados.clear()
        avisar_lugares(c, {}, d + 5), avisar_lugares(c, {}, d + 10)
        assert [m[0] for m in mandados] == ["Portón: abierto"] * 2 and mandados[1][2] == "/lugares/ver?id=3"
        for k in range(3):
            aprender.marcar({"id": str(k), "camera": "a_fija", "label": "alarma", "descartada": False, "data": {"top_score": .6, "description": None}}, "", "", None)
        s = {"id": "s", "camera": "a_fija", "label": "alarma", "start_time": d, "data": {"top_score": .6}}
        va = lambda **k: len(sonidos_que_avisan({**INICIAL, "sonidos": ["alarma"]}, [{**s, **k}], {}, {}, d))
        assert not va() and va(data={"top_score": .65}) and va(camera="b")
        aprender.ARCHIVO = antes
    buscar.BUSCADOS, buscar.preguntar = real[:2]
    globals().update(pedir_eventos=real[2], mandar=real[3])
    assert quien({"sub_label": "Ana_Paz"}) == "Parece Ana Paz" and quien({"sub_label": None}) == "Persona sin reconocer"
    probar_permisos()
    print("pruebas bien")


def probar_permisos():
    """La web de verdad, con datos de mentira y un motor simulado: qué puede cada uno en cada ruta."""
    import inspect, tempfile
    from http.client import HTTPConnection
    from marco import AJUSTES as ajustes_menu
    llego, casa, g = [], f"127.{secrets.randbelow(250) + 2}.{secrets.randbelow(250)}.7", globals()  # una dirección propia, siempre de esta PC: el 1984 es fijo
    ev = {"id": "1.5-ab", "camera": "c1", "label": "person", "sub_label": None, "start_time": 1e9, "end_time": 1e9 + 9, "descartada": False, "guardado": False, "revisado": False, "data": {"top_score": .8, "description": ""}}
    cam = {"titulo": "Patio", "bien": True, "graba": True, "hora": 1, "vivo": "c1_vivo", "mueve": True, "habla": True}

    class Motor(BaseHTTPRequestHandler):
        def do_GET(s):
            llego.append(f"{s.command} {s.path}")
            s.rfile.read(int(s.headers.get("Content-Length") or 0))
            r = urlsplit(s.path).path.removeprefix("/api/")
            if r == "ws" and "c1_vivo" not in s.path:  # como go2rtc: lo rechaza y sigue atendiendo por la misma conexión
                s.send_response(400)
                s.send_header("Content-Length", "0")
                s.end_headers()
                s.close_connection = False
                return
            s.send_response(101 if r == "ws" else 200)
            s.send_header("Content-Type", "application/json")
            s.end_headers()
            try:
                while r == "ws":
                    s.wfile.write(b"video")
                    time.sleep(.02)
            except OSError:
                return
            s.wfile.write(json.dumps({"id": 1} if s.command == "POST" else {"estado": {"camaras": {"c1": cam, "c2": {**cam, "mueve": False, "vivo": "c2_vivo"}}}, "events": [ev], "filtros": {"nombres": [], "zonas": [], "sinver": 1}, "guardados": [{"id": 1, "camara": "c1", "desde": 1e9, "hasta": 1e9 + 9, "nombre": "", "evento": ev["id"], "caso": None}],
                                      "movimiento/c2": {"mirado": 0, "ratos": []}, "clip/c1": {"archivo": "x.mp4"}, "actividad": {}, "faces": {"train": []}, "ignorado/c1": None, "ignorado/c2": {"total": 0, "partes": []}, "conserva/c1": {"dias": 30, "hay": False}, "estadisticas": {"desde": 1, "inicio": None, "que": {}}}.get(r, {"grabado": [], "eventos": [], "movido": []} if r.startswith("linea") else [])).encode())

        do_POST, log_message = do_GET, lambda *a: None

    abiertos = []

    def abrir(puerto, clase, donde="127.0.0.1"):
        s = ThreadingHTTPServer((donde, puerto), clase)
        s.daemon_threads = True
        abiertos.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s

    antes = [(m, k, getattr(m, k)) for m, k in ((ingreso, "DATOS"), (navegador, "ARCHIVO"), (navegador, "publica"), (navegador, "mandar"), (paginas, "MOTOR"), (ronda, "DATOS"), (ronda, "CAMARAS"), (buscar, "BUSCADOS"), (buscar, "preguntar"), (opinion, "ARCHIVO"), (aprender, "ARCHIVO"))]
    propias, pruebas, real = {k: g[k] for k in ("ANTES", "MOTOR", "ARCHIVO", "AJUSTES", "mandar", "urlopen")}, [], urlopen
    with tempfile.TemporaryDirectory() as tmp:
        try:
            motor, _ = abrir(0, Motor, casa), abrir(1984, Motor, casa)
            url = f"http://{casa}:{motor.server_port}"
            pisos.ARCHIVO = tmp + "/pisos.json"
            g.update(MOTOR=url, ARCHIVO=tmp + "/avisos.json", AJUSTES=tmp + "/ajustes.json", ANTES=tmp + "/antes.json", mandar=lambda *a: pruebas.append("ntfy"),
                     urlopen=lambda r, *a, **k: real(r if isinstance(r, Request) or "//ronda:" not in r else url + "/api/objetos", *a, **k))
            import camaras
            for (m, k, _), v in zip(antes, (tmp + "/ingreso", tmp + "/ingreso/n.json", lambda: "x", lambda *a, solo=None: pruebas.append(solo) or 1, url, tmp, {"c1": {**camaras.GENERAL, "titulo": "Patio"}}, tmp + "/b.json", lambda *a, **k: [], tmp + "/o.json", tmp + "/aprendido.db")):
                setattr(m, k, v)
            guardar({**INICIAL, "canal": "secreto-canal"})
            ingreso.cambiar("ana", "una clave larga")  # como la dueña: sin permiso anotado
            web, corta = abrir(0, Web), abrir(0, Web)
            corta.server_port = 8972  # se comporta como el de /avisos
            sesiones = {None: "", "ana": ingreso.entrar("ana", "una clave larga", "1")}

            def pedir(quien, metodo, ruta, puerto=web, cuerpo=None, **cabeceras):
                c = HTTPConnection("127.0.0.1", puerto.server_address[1], timeout=20)
                try:
                    c.putrequest(metodo, ruta, skip_host=True)
                    for k, v in {"Host": "x", "Cookie": "aicam=" + sesiones.get(quien, ""), **{k.replace("_", "-"): v for k, v in cabeceras.items()}, **({"Content-Length": len(urlencode(cuerpo or {}))} if metodo == "POST" else {})}.items():
                        c.putheader(k, str(v))
                    c.endheaders(urlencode(cuerpo or {}).encode() if metodo == "POST" else None)
                    r = c.getresponse()
                    return r.status, r.read().decode("utf-8", "replace"), r.headers.get("Content-Type", "")
                finally:
                    c.close()

            def alta(nombre, permiso="mirar"):
                codigo, texto, _ = pedir("ana", "POST", "/personas", cuerpo={"accion": "agregar", "usuario": nombre, "permiso": permiso})
                clave = re.search(r'id="recien" value="([\w-]+)"', texto)[1]
                assert codigo == 200 and texto.count(clave) == 1 and clave not in pedir("ana", "GET", "/personas")[1]
                sesiones[nombre] = ingreso.entrar(nombre, clave, nombre)
                return clave

            alta("beto")
            # la interfaz va con versión y se guarda; las páginas, nunca, y viajan comprimidas
            i = interfaz()
            assert len(i) == len(ESTATICOS) - 1 and all(re.search(r"\?v=[0-9a-f]{12}$", k) for k in i)
            for k, v in i.items():
                nombradas = {m[0] for m in re.finditer(r"(?:/avisos/[a-z]+\.(?:js|css|svg|woff2)|/video-rtc\.js)(?:\?v=\w+)?(?=[\")])", v.decode("latin-1"))}
                assert nombradas <= set(i) or "trabajador" in k, (k, nombradas - set(i))
            def cabeza(ruta, **c):
                with real(Request(f"http://127.0.0.1:{web.server_port}{ruta}", headers={"Cookie": "aicam=" + sesiones["ana"], **c})) as r:
                    return r.headers, r.read()
            este = next(k for k in i if "estilo" in k)
            assert "immutable" in cabeza(este)[0]["Cache-Control"] and cabeza(este)[1] == i[este] and cabeza(este[:-1])[0]["Cache-Control"] == cabeza("/")[0]["Cache-Control"] == "no-store"
            h, b = cabeza("/", **{"Accept-Encoding": "gzip"})
            assert h["Content-Encoding"] == "gzip" and este in gzip.decompress(b).decode() and "Content-Encoding" not in cabeza("/")[0]
            foto, viene = "/api/events/1.5-ab/thumbnail.jpg", {"User-Agent": "x AIcamApp/1"}
            assert "immutable" in cabeza(foto, **viene)[0]["Cache-Control"] and cabeza(foto)[0]["Cache-Control"] == cabeza("/api/c1/latest.jpg", **viene)[0]["Cache-Control"] == cabeza(foto.replace("1.5", f"{time.time():.1f}"), **viene)[0]["Cache-Control"] == "no-store"
            # un teléfono de cámara: solo quien manda, y a go2rtc le llega el video tal cual
            global TELEFONOS, ESPERA
            TELEFONOS, ronda.CAMARAS["tel"] = tmp + "/telefonos.json", {**camaras.GENERAL, "titulo": "T", "telefono": True}
            assert [pedir(q, "POST", r, cuerpo={"accion": "prender"})[0] for q in (None, "beto") for r in ("/telefono", "/telefono/video")] == [401, 401, 403, 403] and not os.path.exists(TELEFONOS)
            assert pedir("ana", "POST", "/telefono", cuerpo={"accion": "prender"})[1] == '{"camara": "tel"}' and ronda.leer_json(TELEFONOS) == {"tel": True} and pedir("ana", "POST", "/telefono/video")[0] == 411
            with socket.create_server(("127.0.0.77", 1984)) as falso:
                llega, vivo = [], g["MOTOR"]
                g["MOTOR"] = "http://127.0.0.77:1"
                def recibir():
                    with falso.accept()[0] as x:
                        while y := x.recv(4096):
                            llega.append(y)
                hilo = threading.Thread(target=recibir)
                hilo.start()
                with socket.create_connection(("127.0.0.1", web.server_port)) as x:
                    x.sendall(f"POST /telefono/video HTTP/1.1\r\nHost: x\r\nCookie: aicam={sesiones['ana']}\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nFLV\r\n1e\r\n\r\n\r\nGET /api/exit HTTP/1.1\r\n\r\n\r\nzz\r\n".encode())
                    x.recv(100)
                hilo.join(5)
                cabeza_, _, resto = b"".join(llega).partition(b"\r\n\r\n")
                assert cabeza_.startswith(b"POST /api/stream.flv?dst=tel HTTP/1.1") and resto == b"3\r\nFLV\r\n1e\r\n\r\n\r\nGET /api/exit HTTP/1.1\r\n\r\n\r\n" and not enviando, resto
                g["MOTOR"] = vivo
            del ronda.CAMARAS["tel"]
            os.remove(TELEFONOS)
            # los avisos para la aplicación
            aprender.ARCHIVO, ESPERA, su, antes_ = tmp + "/ingreso/n.db", 2, lambda r: json.loads(r[1]), (aprender.ARCHIVO, ESPERA, g["urlopen"], navegador.mandar)
            assert su(pedir("beto", "GET", "/avisos/nuevos")) == {"hasta": 0, "avisos": []} and pedir(None, "GET", "/avisos/nuevos?n=0")[0] == 401
            def sin_red(*a, **k):
                raise OSError("sin red")
            g["urlopen"], navegador.mandar, escuchando[0] = sin_red, lambda *a, **k: 0, 0
            try:
                propias["mandar"]({"canal": "x"}, "nadie", "b")
                raise AssertionError("tenía que fallar")
            except OSError:
                pass
            sale = threading.Timer(.7, propias["mandar"], ({"canal": "x"}, "Persona en Patio", "Ana", "/historial/ver?id=1", "confirmar"))  # sin ntfy, pero con una aplicación esperando
            sale.start()
            r = su(pedir("beto", "GET", "/avisos/nuevos?n=0"))
            assert r["hasta"] == 1 and [(a["titulo"], a["ir"], a["nivel"]) for a in r["avisos"]] == [("Persona en Patio", "/historial/ver?id=1", "confirmar")], r
            assert "aicam=" + sesiones["beto"] in cabeza("/avisos/nuevos", Cookie="aicam=" + sesiones["beto"])[0]["Set-Cookie"]
            empezo = time.time()
            assert su(pedir("beto", "GET", "/avisos/nuevos?n=1")) == {"hasta": 1, "avisos": []} and time.time() - empezo > 1.5 and su(pedir("beto", "GET", "/avisos/nuevos?n=9"))["hasta"] == 1
            aprender.ARCHIVO, ESPERA, g["urlopen"], navegador.mandar = antes_
            assert [pedir(q, "GET", "/app/version.json")[0] for q in (None, "beto")] == [303, 404] and pedir("beto", "GET", "/app/../personas")[0] == 403
            assert "/app/AIcam.apk" in pedir("beto", "GET", "/cuenta")[1] and "/app/AIcam.apk" not in pedir("beto", "GET", "/cuenta", User_Agent="AIcamApp/1")[1]
            datos = "&".join(f"{k}={v}" for k, v in {"c": "c1", "camara": "c1", "id": ev["id"], "texto": "gato", "desde": 1, "hasta": 5, "hora": "10:00", "momento": "", "quitar": "1"}.items())
            mirar = MIRAR["GET"] | {"/api/c1/latest.jpg", "/api/c1_fija/latest.jpg", f"/api/events/{ev['id']}/thumbnail.jpg", f"/api/events/{ev['id']}/snapshot.jpg", "/api/cambio/c2"}
            # todo lo que parece una ruta en el código, así entra también lo que se agregue después
            rutas = mirar | set(paginas.PAGINAS) | set(ensenar.PAGINAS) | {r for r, *_ in ajustes_menu} | {r for r in re.findall(r'"(/[a-z/.-]*)"', inspect.getsource(Web)) if r not in ("/login", "/api/", "/api/faces/", "/api/mover/", "/api/hablar/")}
            rutas |= {"/api/" + r for r in ("events", "vistos", "filtros", "guardados", "guardados/1/quitar", "actividad", "donde/c1", "estado", "tramos/c1", "linea/c1", "movimiento/c1", "clip/c1", "mover/c1", "hablar/c1", "faces", "faces/ana/foto/x.jpg", "faces/ana/register", "faces/ana/delete", "events/1-a/description", "")}
            raras = ["/api/%66aces", "/api//faces", "//api/faces", "/api/c1/../faces", "/api/c1/latest.jpg/../../faces", "/api/c1%2Flatest.jpg", "/api/events/%2e%2e/faces/thumbnail.jpg", "/api/events/1.5-ab/thumbnail.jpg/", "/api/cambio/c1%2f..", "/api/cambio/../faces", "/api/%C3%B1/latest.jpg",
                     "/avisos//", "/avisos/navegador/", "/avisos/%6eavegador", "/avisos/navegador/../rondas", "/historial/../personas", "/historial/..", "//personas", "/%70ersonas", "/Personas", "/personas/", "/./personas", "http://x/personas", "http://x/api/faces", "/api/ws/", "/api/ws%2f..%2ffaces", "/no-existe"]
            for r in sorted(rutas) + raras:
                llego.clear()
                nadie, beto = pedir(None, "GET", r + "?" + datos), pedir("beto", "GET", r + "?" + datos)
                assert nadie[0] == 401 if r.startswith("/api/") or r in DE_DATOS else nadie[0] in (303, 401), (r, nadie[:2])
                if r in mirar and r != "/api/ws":  # sin pedir websocket contesta 403 a cualquiera: se prueba abajo
                    assert beto[0] == (404 if r in ("/clip", "/casos/bajar") else 200), (r, beto[:2])
                    assert all(x not in beto[1] for x in ("/ajustes", "secreto-canal", 'id="mando"', 'id="hablar"', 'name="modo"')) and not any(x.startswith("POST") for x in llego), (r, llego)
                elif r != "/api/ws":
                    assert beto[0] == 403 and not llego and ("puede mirar" in beto[1]), (r, beto[:2], llego)
                    assert r in raras or beto[2].startswith("application/json" if r.startswith("/api/") or r in DE_DATOS else "text/html"), (r, beto[2])
                if r in rutas and r != "/api/ws":
                    ana = pedir("ana", "GET", r + "?" + datos)
                    assert ana[0] == 200 if r in (set(paginas.PAGINAS) | set(ensenar.PAGINAS) | mirar) - {"/clip", "/casos/bajar"} or r in dict(x[:2] for x in ajustes_menu) else ana[0] in (200, 404), (r, ana[:2])
            llego.clear()
            pedir("beto", "GET", "http://x/api/c1/latest.jpg?h=5#/api/faces")
            assert llego == ["GET /api/c1/latest.jpg?h=5"]
            llego.clear(), pedir("beto", "GET", "/historial/ver?id=1.5-ab"), pedir("ana", "GET", "/historial/ver?id=1.5-ab")
            assert [x for x in llego if x.startswith("POST")] == ["POST /api/vistos"]  # solo el de ana
            for r, bien in (("/", 403), ("navegador", 403), ("/navegador", 200), ("/navegador/", 403), ("/rondas", 403), ("//zonas", 403), ("/../api/faces", 403), ("/api/faces", 403), ("?x=1", 403)):
                assert pedir("beto", "GET", r, corta)[0] == bien, r
            assert pedir("ana", "GET", "/", corta)[0] == 200 and not MIRAR_MOTOR.fullmatch("/api/ñ/latest.jpg")

            for r in sorted(rutas | {"/historial/ver?id=1.5-ab", "/api/faces/x/register", "/api/mover/c1?x=1"}) + raras:
                llego.clear()
                if r.split("?")[0] in MIRAR["POST"]:
                    assert pedir(None, "POST", r)[0] == 401
                    continue
                for cuerpo in ({}, {"modo": "afuera", "accion": "vistos", "hasta": "5"}, {"accion": "guardar", "camara": "c1", "desde": "5"}, {"accion": "quitar", "id": "1", "usuario": "ana"}, {"accion": "falsa", "id": ev["id"]}, {"accion": "tomar", "estado": "abierto"}):
                    nadie, beto = pedir(None, "POST", r, cuerpo=cuerpo), pedir("beto", "POST", r, cuerpo=cuerpo)
                    assert nadie[0] == 401 and beto[0] == 403 and "puede mirar" in beto[1] and not llego, (r, beto, llego)
            assert leer() == {**INICIAL, "canal": "secreto-canal"} and not pruebas and sorted(os.listdir(tmp)) == ["avisos.json", "ingreso"]
            for m in ("HEAD", "PUT", "DELETE"):
                assert pedir("beto", m, "/api/faces")[0] == 501
            assert pedir("beto", "POST", "/personas", cuerpo={"accion": "permiso", "usuario": "beto", "permiso": "todo"}, Sec_Fetch_Site="same-origin")[0] == 403 and ingreso.permiso_de("beto") == "mirar"

            llego.clear()
            for r, cuerpo, bien in (("/", {"modo": "afuera"}, 303), ("/historial", {"accion": "vistos", "hasta": "5"}, 303), ("/historial/ver?id=1.5-ab", {"accion": "guardar"}, 303), ("/grabaciones", {"accion": "guardar", "camara": "c1", "desde": "5"}, 303), ("/guardados", {"accion": "quitar", "id": "1"}, 303),
                                    ("/api/mover/c1?x=1", {}, 200), ("/api/hablar/c1", {"x": "a" * 30000}, 200), ("/api/mover/c1", {"x": "a" * 30000}, 413), ("/api/faces/x/delete", {}, 200), ("/api/vistos", {}, 404), ("/avisos/rondas", {"camara": "c1", "accion": "panorama"}, 200), ("/avisos/zonas", {"camara": "c1", "lugares": "[]", "pintura": f".{pisos.ANCHO * pisos.ALTO}"}, 200), ("/avisos/zonas", {"camara": "c1", "lugares": "[]", "pintura": "A5"}, 400), ("/avisos/", {"accion": "probar"}, 200), ("/avisos/buscados", {"accion": "quitar"}, 200), ("/no-existe", {}, 404)):
                assert pedir("ana", "POST", r, cuerpo=cuerpo)[0] == bien, r
            quedan = lambda **c: (pedir("ana", "POST", "/avisos/ignorado", cuerpo=c), ronda.leer_json(AJUSTES, {}).get("atentas"))
            (codigo, texto, _), a = quedan(camara="c1")
            assert codigo == 200 and a == ["c1"] and "atiende todo el movimiento" in texto and 'id="usa-c1" name="usa">' in texto and 'id="usa-c2" name="usa" checked' in texto, texto
            assert pedir("beto", "POST", "/avisos/grabacion", cuerpo={"todo": 3})[0] == 403 and pedir("ana", "POST", "/avisos/grabacion", cuerpo={"todo": "x"})[0] == 400 and pedir("ana", "POST", "/avisos/grabacion", cuerpo={"accion": "grabacion", "todo": 3, "movimiento": 7, "personas": 30, "sensibilidad": 30})[0] == 200 and ronda.leer_json(AJUSTES) == {**ajustes_nuevos({k: [str(v)] for k, v in {"todo": 3, "movimiento": 7, "personas": 30, "sensibilidad": 30}.items()}), "atentas": ["c1"]}
            assert quedan(camara="zz")[0][0] == 400 and quedan(camara="c1", usa="on")[1] == []
            assert leer()["modo"] == "afuera" and [x for x in llego if x[0] == "P"] == ["POST /api/vistos", "POST /api/guardados", "POST /api/guardados", "POST /api/guardados/1/quitar", "POST /api/mover/c1?x=1", "POST /api/hablar/c1?", "POST /api/faces/x/delete?"] and pruebas == ["ntfy"]

            llego.clear()
            assert [pedir(u, "POST", "/api/hablar/c1", cuerpo={"x": "a" * n}, **k)[0] for u, n, k in ((None, 9, {}), ("beto", 9, {}), ("beto", 30000, {}), ("ana", 9, {"Sec_Fetch_Site": "cross-site"}), ("ana", 9, {"Origin": "https://otra"}))] == [401, 403, 413, 403, 403] and not llego
            with socket.create_connection(web.server_address, 10) as c:  # solo dice cuánto va a mandar: se lo rechaza antes de leerlo
                c.sendall(f"POST /api/hablar/c1 HTTP/1.1\r\nHost: x\r\nCookie: aicam={sesiones['ana']}\r\nContent-Length: 1000001\r\n\r\n".encode())
                assert b" 413 " in c.recv(99) and not llego
            assert 'id="hablar"' in pedir("ana", "GET", "/camara?c=c1")[1]

            # modo casa automático: el teléfono solo dice si está cerca, y nadie más lo puede decir por él
            for u, dice in (("beto", "si"), ("ana", "no")):
                pedir(u, "GET", "/avisos/nuevos", X_AIcam_Casa=dice)
            assert sorted((f["usuario"], f["cerca"]) for f in presencia.leer()["telefonos"].values()) == [("ana", False), ("beto", True)]
            pedir("beto", "GET", "/avisos/nuevos")
            assert [f["usuario"] for f in presencia.leer()["telefonos"].values()] == ["ana"]
            assert pedir("beto", "POST", "/avisos/presencia", cuerpo={"al_salir": "afuera"})[0] == 403 and pedir("ana", "POST", "/avisos/presencia", cuerpo={"al_salir": "x"})[0] == pedir("ana", "POST", "/avisos/presencia", cuerpo={"al_salir": "afuera", "cara-ana": "nadie"})[0] == 400
            assert pedir("ana", "POST", "/avisos/presencia", cuerpo={"activo": "on", "al_salir": "horario", "aparte-c1": "on", "aparte-zz": "on"})[0] == 200 and presencia.leer()["activo"] and leer()["aparte"] == ["c1"]
            assert "lejos de la casa" in pedir("ana", "GET", "/avisos/presencia")[1]

            # copias: sin secretos, solo para quien manda, y al restaurar queda igual
            guardar({**leer(), "caidas": True, "ronda": "quietas", "sonidos": ["grito"]})
            t = pedir("ana", "GET", "/avisos/perfil/copia")[1]
            huella, una = json.loads(pedir("ana", "GET", "/avisos/nuevos")[1])["perfil"], json.loads(t)
            assert "secreto-canal" not in t and "telefonos" not in una["presencia"] and "perfil" not in json.loads(pedir("beto", "GET", "/avisos/nuevos")[1])
            def poner(quien, x):
                c = HTTPConnection("127.0.0.1", web.server_address[1], timeout=20)
                c.request("POST", "/avisos/perfil", x if isinstance(x, str) else json.dumps(x), {"Cookie": "aicam=" + sesiones[quien]})
                return c.getresponse().status
            guardar({**leer(), "pausa": 55, "aparte": []}), ronda.escribir_json(AJUSTES, {}), presencia.cambiar(False, "afuera", {})
            assert copia()[0] != huella and poner("beto", una) == 403
            for malo in ("{", "[]", "3", {}, {**una, "avisos": {**una["avisos"], "pausa": 1e9}}, {**una, "grabacion": {}}, {**una, "pisos": {"lugares": [{}], "pintado": {}}}, {**una, "rondas": {"c1": {"casa": {"x": 9, "y": 0}}}}):
                assert poner("ana", malo) == 400 and leer()["pausa"] == 55 and not os.path.exists(ANTES), malo
            assert poner("ana", una) == 200 and copia()[0] == huella and leer()["canal"] == "secreto-canal" and ronda.leer_json(ANTES)["avisos"]["pausa"] == 55, (una, copia()[1])
            os.remove(ANTES)

            # enseñar: ana puede; beto ve los estados y nada más
            llego.clear()
            for r, cuerpo, bien in (("/historial/ver?id=1.5-ab", {"accion": "falsa"}, 303), ("/repaso", {"accion": "borrar", "id": ev["id"]}, 303), ("/repaso", {"accion": "otra", "id": ev["id"]}, 400), ("/lugares", {"accion": "crear", "nombre": "Portón <x>", "camara": "c2", "parte": "todo", "estados": "abierto, cerrado"}, 303),
                                    ("/lugares/ver?id=1", {"accion": "tomar", "estado": "abierto"}, 303), ("/lugares/ver?id=1", {"accion": "x"}, 400), ("/aprendido", {"accion": "x"}, 400)):
                assert pedir("ana", "POST", r, cuerpo=cuerpo)[0] == bien, r
            assert [x for x in llego if x[0] == "P"] == ["POST /api/events/1.5-ab/description"] * 2
            for r in ("/", "/lugares", "/lugares/ver?id=1"):
                beto = pedir("beto", "GET", r)
                assert beto[0] == 200 and "Portón &lt;x&gt;" in beto[1] and "<x>" not in beto[1] and "<form" not in beto[1] and "data:image" not in beto[1], r
                assert r == "/" or "<form" in pedir("ana", "GET", r)[1]

            # cada uno con sus aparatos
            sub = lambda x: json.dumps({"endpoint": "https://fcm.googleapis.com/" + x, "keys": {"p256dh": "B" * 87, "auth": "A" * 22}})
            for u in ("ana", "beto"):
                assert pedir(u, "POST", "/avisos/navegador", cuerpo={"accion": "anotar", "sub": sub(u)})[0] == 200
            de = {n["usuario"]: i for i, n in ronda.leer_json(navegador.ARCHIVO).items()}
            pruebas.clear()
            assert de["ana"] not in pedir("beto", "GET", "/avisos/navegador")[1] and de["beto"] in pedir("ana", "GET", "/avisos/navegador")[1]
            assert [pedir("beto", "POST", "/avisos/navegador", cuerpo={"accion": a, "id": i})[0] for a in ("quitar", "probar", "x") for i in (de["ana"], "")] == [404] * 6 and not pruebas and len(ronda.leer_json(navegador.ARCHIVO)) == 2
            assert pedir("beto", "POST", "/avisos/navegador", cuerpo={"accion": "probar", "id": de["beto"]})[0] == 200 and pruebas == [de["beto"]]

            # el video en vivo: anda, y se corta cuando le cierran la sesión
            Web.cada = .1
            c = socket.create_connection(web.server_address, 10)
            c.sendall(f"GET /api/ws?src=c1 HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nSec-WebSocket-Key: {'a' * 22}==\r\nCookie: aicam={sesiones['beto']}\r\n\r\n".encode())
            assert b" 101 " in c.recv(100)
            vieja = sesiones["beto"]
            texto = pedir("ana", "POST", "/personas", cuerpo={"accion": "clave", "usuario": "beto"})[1]
            limite = time.time() + 10
            while c.recv(65536):
                assert time.time() < limite, "sigue viendo"
            c.close()
            assert pedir("beto", "GET", "/")[0] == 303
            clave = re.search(r'id="recien" value="([\w-]+)"', texto)[1]
            sesiones["beto"] = ingreso.entrar("beto", clave, "2")
            assert vieja != sesiones["beto"] and pedir("beto", "POST", "/cuenta", cuerpo={"accion": "clave", "actual": clave, "nueva": "otra clave larga"})[0] == 200 and ingreso.entrar("beto", "otra clave larga", "2") and ingreso.permiso_de("beto") == "mirar"

            # si el video no se acepta, por esa conexión no se puede colar otro pedido
            llego.clear()
            c = socket.create_connection(web.server_address, 10)
            c.sendall(f"GET /api/ws?src=c2 HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nSec-WebSocket-Key: {'a' * 22}==\r\nCookie: aicam={sesiones['beto']}\r\n\r\nPOST /api/config HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n".encode())
            todo = b""
            while x := c.recv(65536):
                todo += x
            c.close()
            time.sleep(.3)
            assert b" 502 " in todo[:20] and not [x for x in llego if "config" in x], (todo[:200], llego)

            # dos pedidos seguidos por la misma conexión, de dos personas: a la segunda no le queda el permiso de la primera
            Web.protocol_version = "HTTP/1.1"
            c = HTTPConnection("127.0.0.1", web.server_port, timeout=20)
            dio = []
            for u in ("ana", "beto", "ana", None):
                c.request("GET", "/personas", headers={"Cookie": "aicam=" + sesiones[u]})
                r = c.getresponse()
                dio.append((r.status, "Ajustes" in r.read().decode()))
            assert dio == [(200, True), (403, False), (200, True), (303, False)], dio
            c.close()
            del Web.protocol_version

            # personas: nadie se deja a sí mismo sin permiso, y quitar no deja nada
            for cuerpo in ({"accion": "quitar", "usuario": "ana"}, {"accion": "permiso", "usuario": "ana", "permiso": "mirar"}, {"accion": "agregar", "usuario": "Beto", "permiso": "mirar"}, {"accion": "agregar", "usuario": "a/b", "permiso": "mirar"}, {"accion": "agregar", "usuario": "caro"}, {}):
                assert pedir("ana", "POST", "/personas", cuerpo=cuerpo)[0] == 400, cuerpo
            assert "Sí, quitar a beto" in pedir("ana", "GET", "/personas?quitar=beto")[1] and "beto" in ingreso.personas()
            assert pedir("ana", "POST", "/personas", cuerpo={"accion": "permiso", "usuario": "beto", "permiso": "todo"})[0] == 200 and pedir("beto", "GET", "/")[0] == 303
            sesiones["beto"] = ingreso.entrar("beto", "otra clave larga", "2")
            assert pedir("beto", "GET", "/personas")[0] == 200
            assert pedir("ana", "POST", "/personas", cuerpo={"accion": "quitar", "usuario": "beto"})[0] == 200 and pedir("beto", "GET", "/")[0] == 303
            assert ingreso.personas() == {"ana": "todo"} and "beto" not in ingreso.leer("permisos") and [n["usuario"] for n in ronda.leer_json(navegador.ARCHIVO).values()] == ["ana"] and pedir("ana", "GET", "/")[0] == 200
        finally:
            for s in abiertos:
                s.shutdown(), s.server_close()
            for m, k, v in antes:
                setattr(m, k, v)
            g.update(propias)
            Web.cada = 10


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    if not os.path.exists(ARCHIVO):
        guardar({**INICIAL, "canal": "aicam-" + secrets.token_urlsafe(12)})
    threading.Thread(target=vigilar, daemon=True).start()
    ThreadingHTTPServer.daemon_threads = True
    threading.Thread(target=ThreadingHTTPServer(("", 8972), Web).serve_forever, daemon=True).start()
    ThreadingHTTPServer(("", 8971), Web).serve_forever()
