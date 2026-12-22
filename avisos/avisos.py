"""Agregado de Frigate: avisa al teléfono (ntfy) si hay una persona fuera de horario y sirve la página de configuración.

La página vive en /avisos de la misma dirección que Frigate y usa su mismo ingreso (solo administradores).
"""
import html, json, os, re, secrets, sys, threading, time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

FRIGATE = os.environ.get("FRIGATE_URL", "http://frigate:5000")
FRIGATE_WEB = os.environ.get("FRIGATE_WEB_URL", "http://frigate:8971")  # con ingreso: dice quién es el usuario
NTFY = os.environ.get("NTFY_URL", "https://ntfy.sh")
ARCHIVO = os.environ.get("AVISOS_ARCHIVO", "/datos/avisos.json")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
NUMEROS = {  # nombre: (texto, mínimo, máximo)
    "segundos": ("Segundos que tiene que quedarse la persona antes de avisar", 0, 600),
    "seguridad": ("Seguridad mínima de que es una persona, en porcentaje", 50, 99),
    "pausa": ("Minutos de espera entre un aviso y otro de la misma cámara", 0, 240),
}
GRABACION = {  # nombre: (texto, mínimo, máximo, opciones de Frigate que cambia)
    "todo": ("Días que se guarda todo el video", 0, 60, ["record.continuous.days"]),
    "movimiento": ("Días que se guarda el video con movimiento", 0, 90, ["record.motion.days"]),
    "personas": ("Días que se guardan las personas y autos detectados", 1, 365,
                 ["record.alerts.retain.days", "record.detections.retain.days", "snapshots.retain.default"]),
}
SENSIBILIDAD = {10: "Alta: detecta cambios chicos", 30: "Media", 50: "Baja: solo cambios grandes"}
MENU = """addEventListener("DOMContentLoaded", () => {
  const n = document.createElement("nav");
  n.setAttribute("aria-label", "Avisos y detección");
  n.style = "position:fixed;right:.75rem;bottom:5rem;z-index:50;display:grid;gap:.5rem;justify-items:end";
  for (const [ruta, texto] of [["/avisos/ia", "Lo que ve la IA"], ["/avisos/caras", "Caras"], ["/avisos/", "Avisos y horarios"]]) {
    const a = document.createElement("a");
    a.href = ruta; a.textContent = texto;
    a.style = "padding:.5rem 1rem;border-radius:.5rem;background:hsl(var(--selected));color:hsl(var(--selected-foreground));font:600 .95rem Inter,system-ui";
    n.append(a);
  }
  document.body.prepend(n);
});"""
ESTATICOS = {"/estilo.css": "text/css", "/ia.js": "text/javascript", "/caras.js": "text/javascript"}
DIAS_RECORTES = 30  # las caras sin nombre que guarda Frigate se borran después de estos días
INICIAL = {
    "activo": True, "segundos": 3, "seguridad": 70, "pausa": 10,
    "dias": [{"abierto": d < 6, "desde": "07:00", "hasta": "13:00" if d == 5 else "18:00"} for d in range(7)],
}
candado = threading.Lock()
estado = {"frigate": None, "aviso": None, "error": ""}


def leer():
    with open(ARCHIVO, encoding="utf-8") as f:
        return json.load(f)


def guardar(c):
    with candado:
        with open(ARCHIVO + ".tmp", "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False, indent=1)
        os.replace(ARCHIVO + ".tmp", ARCHIVO)


def en_horario(c, t):
    """True si a esa hora es normal que haya gente. Un horario puede cruzar la medianoche (22:00 a 06:00)."""
    hora, hoy, ayer = t.strftime("%H:%M"), c["dias"][t.weekday()], c["dias"][(t.weekday() - 1) % 7]
    if hoy["abierto"]:
        if hoy["desde"] < hoy["hasta"]:
            if hoy["desde"] <= hora < hoy["hasta"]:
                return True
        elif hora >= hoy["desde"]:
            return True
    return ayer["abierto"] and ayer["desde"] >= ayer["hasta"] and hora < ayer["hasta"]


def merece_aviso(c, e, ahora):
    fin = e.get("end_time") or ahora
    return (c["activo"] and not en_horario(c, datetime.fromtimestamp(fin))
            and fin - e["start_time"] >= c["segundos"]
            and ((e.get("data") or {}).get("top_score") or 0) * 100 >= c["seguridad"])


def mandar(c, titulo, texto):
    cuerpo = json.dumps({"topic": c["canal"], "title": titulo, "message": texto, "priority": 5}).encode()
    urlopen(Request(NTFY, cuerpo, {"Content-Type": "application/json"}), timeout=15).close()


def quien(e):
    """Texto del aviso: el nombre si Frigate reconoció la cara. No reconocerla no prueba que sea un extraño."""
    n = e.get("sub_label")
    n = n[0] if isinstance(n, list) else n
    return f"Parece {n.replace('_', ' ')}" if n else "Persona sin reconocer"


def recortes_viejos(archivos, ahora):
    """Los nombres empiezan con la hora de la detección: 1797946932.23-abc123-..."""
    viejos = []
    for a in archivos:
        m = re.match(r"\d{9,}", a)
        if m and ahora - int(m[0]) > DIAS_RECORTES * 86400:
            viejos.append(a)
    return viejos


def pedir_eventos(**filtro):
    with urlopen(f"{FRIGATE}/api/events?" + urlencode({"labels": "person", "limit": 100, **filtro}), timeout=10) as r:
        return json.load(r)


def vigilar():
    limpieza = 0
    avisados, ultimo = {}, {}  # id del evento -> hora; cámara -> hora del último aviso
    while True:
        try:
            ahora, c = time.time(), leer()
            eventos = {e["id"]: e for e in pedir_eventos(in_progress=1) + pedir_eventos(after=ahora - 120)}
            estado["frigate"] = ahora
            for e in eventos.values():
                cam = e["camera"]
                if e["id"] in avisados or ahora - ultimo.get(cam, 0) < c["pausa"] * 60 or not merece_aviso(c, e, ahora):
                    continue
                hora = datetime.fromtimestamp(e["start_time"]).strftime("%H:%M")
                mandar(c, "Persona fuera de horario", f"{quien(e)}. Cámara {cam}. Apareció a las {hora}.")
                avisados[e["id"]] = ultimo[cam] = estado["aviso"] = ahora
            avisados = {i: h for i, h in avisados.items() if ahora - h < 86400 or i in eventos}
            if ahora - limpieza > 3600:
                limpieza = ahora
                viejos = recortes_viejos(frigate("/api/faces").get("train", []), ahora)
                if viejos:
                    frigate("/api/faces/train/delete", "POST", {"ids": viejos})
            estado["error"] = ""
        except Exception as x:  # sin red o Frigate reiniciando: se reintenta, el aviso no se pierde
            estado["error"] = str(x)
            print("error:", x, file=sys.stderr, flush=True)
        time.sleep(5)


def frigate(ruta, metodo="GET", datos=None):
    pedido = Request(FRIGATE + ruta, json.dumps(datos).encode() if datos is not None else None, {"Content-Type": "application/json"}, method=metodo)
    with urlopen(pedido, timeout=20) as r:
        return json.load(r)


def leer_grabacion():
    conf, v = frigate("/api/config"), {}
    for k, (_, _, _, claves) in GRABACION.items():
        x = conf
        for parte in claves[0].split("."):
            x = x[parte]
        v[k] = round(x)
    # shortcut: la sensibilidad es la misma para todas las cámaras, separar cuando una necesite otra
    v["caras"] = int(conf["face_recognition"]["enabled"])
    v["sensibilidad"] = next(iter(conf["cameras"].values()))["motion"]["contour_area"]
    return v


def numero(f, k, texto, a, b):
    v = f.get(k, [""])[0]
    if not v.isdecimal() or not a <= int(v) <= b:
        raise ValueError(f"{texto}: tiene que ser un número entre {a} y {b}.")
    return int(v)


def cambios_grabacion(f, actual):
    """Datos para mandarle a Frigate, o {} si no cambió nada. Levanta ValueError con un texto para mostrar."""
    nuevo = {k: numero(f, k, t, a, b) for k, (t, a, b, _) in GRABACION.items()}
    nuevo["sensibilidad"] = numero(f, "sensibilidad", "Sensibilidad al movimiento", 1, 500)
    nuevo["caras"] = int("caras" in f)
    claves = {k: v[3] for k, v in GRABACION.items()} | {"sensibilidad": ["motion.contour_area"], "caras": ["face_recognition.enabled"]}
    datos = {}
    for k, valor in nuevo.items():
        for clave in claves[k] if valor != actual[k] else []:
            *camino, final = clave.split(".")
            d = datos
            for parte in camino:
                d = d.setdefault(parte, {})
            d[final] = bool(valor) if k == "caras" else valor
    return datos


def desde_formulario(f, c):
    """Devuelve la configuración nueva o levanta ValueError con un texto para mostrar."""
    uno = lambda k: f.get(k, [""])[0]
    nuevo = {**c, "activo": "activo" in f, "dias": []}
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


TEMA = """<script>
{ // mismo tema que eligió el usuario en Frigate
  let t = {}; try { t = JSON.parse(localStorage.getItem("frigate-ui-theme")) || {} } catch {}
  const oscuro = t.theme === "dark" || (t.theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.add(oscuro ? "dark" : "light", ...(t.colorScheme ? [t.colorScheme] : []));
}</script>"""


def hoja_frigate():
    """Dirección de la hoja de estilos de Frigate; el nombre cambia en cada versión."""
    try:
        with urlopen(FRIGATE_WEB + "/", timeout=5) as r:
            return re.search(r'href="(/assets/index-[^"]+\.css)"', r.read().decode()).group(1)
    except (OSError, AttributeError):
        return ""


def marco(titulo, contenido, menu=""):
    """Esqueleto común de las páginas propias, con el estilo de Frigate."""
    hoja = hoja_frigate()
    return f"""<!DOCTYPE html><html lang="es-AR"><head><meta charset="utf-8"><title>{titulo}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">{TEMA}
{f'<link rel="stylesheet" href="{hoja}">' if hoja else ""}<link rel="stylesheet" href="/avisos/estilo.css"></head><body>
<header class="barra"><a class="boton segundo" href="/">Volver a las cámaras</a><h1>{titulo}</h1></header>
<div class="cuerpo">{menu}<main>{contenido}</main></div></body></html>"""


def fila_numero(k, texto, minimo, maximo, valor):
    return f"""<div class="fila"><label for="{k}">{texto}</label>
<input type="number" id="{k}" name="{k}" min="{minimo}" max="{maximo}" value="{valor}" required></div>"""


def llave(id, nombre, texto, prendida):
    return f"""<label class="llave" for="{id}"><input type="checkbox" role="switch" id="{id}" name="{nombre}"{" checked" if prendida else ""}> {texto}</label>"""


def pagina(c, mensaje="", mal=False):
    cuando = lambda t: datetime.fromtimestamp(t).strftime("%d/%m a las %H:%M") if t else "todavía ninguno"
    bien = estado["frigate"] and time.time() - estado["frigate"] < 60 and not estado["error"]
    dias = "".join(f"""<fieldset class="fila"><legend>{d}</legend>
{llave(f"a{i}", f"abierto{i}", f'Puede haber gente<span class="sr-only"> el {d.lower()}</span>', v["abierto"])}
<span class="horas"><label for="d{i}">Desde</label> <input type="time" id="d{i}" name="desde{i}" value="{v['desde']}" required>
<label for="h{i}">hasta</label> <input type="time" id="h{i}" name="hasta{i}" value="{v['hasta']}" required></span></fieldset>"""
                   for i, (d, v) in enumerate(zip(DIAS, c["dias"])))
    numeros = "".join(fila_numero(k, *v, c[k]) for k, v in NUMEROS.items())
    try:
        g = leer_grabacion()
        opciones = {g["sensibilidad"]: f"Otra: {g['sensibilidad']}"} | SENSIBILIDAD
        grabacion = '<form method="post">' + "".join(fila_numero(k, t, a, b, g[k]) for k, (t, a, b, _) in GRABACION.items()) + f"""
<div class="fila"><label for="sensibilidad">Sensibilidad al movimiento</label><select id="sensibilidad" name="sensibilidad">{"".join(
    f'<option value="{v}"{" selected" if v == g["sensibilidad"] else ""}>{t}</option>' for v, t in opciones.items())}</select></div>
<div class="fila">{llave("caras", "caras", "Reconocer caras", g["caras"])}</div>
<button name="accion" value="grabacion">Guardar grabación y detección</button></form>"""
    except Exception:  # Frigate reiniciando: el resto de la página tiene que seguir sirviendo
        grabacion = "<p>Frigate no responde o se está reiniciando. Volvé a cargar la página en un minuto.</p>"
    menu = """<nav class="menu" aria-label="Secciones"><ul><li><a href="#avisos">Avisos</a></li><li><a href="#horarios">Horarios</a></li>
<li><a href="#grabacion">Grabación</a></li><li><a href="#telefono">Teléfono</a></li><li><a href="/avisos/ia">Lo que ve la IA</a></li><li><a href="/avisos/caras">Caras</a></li></ul></nav>"""
    return marco("Avisos y horarios", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<p class="estado{"" if bien else " mal"}">{"El vigilante está funcionando." if bien else "Atención: el vigilante tiene un problema. " + html.escape(estado["error"])}
Último aviso: {cuando(estado["aviso"])}.</p>
<form method="post" style="display:contents">
<section class="tarjeta" id="avisos"><h2>Avisos</h2><p class="ayuda">Llegan al teléfono cuando hay una persona fuera de horario.</p>
<div class="fila">{llave("activo", "activo", "Avisar cuando haya una persona fuera de horario", c["activo"])}</div>{numeros}</section>
<section class="tarjeta" id="horarios"><h2>Horarios</h2><p class="ayuda">Fuera de estas horas llega un aviso. Si un día queda apagado, avisa todo el día. Si la hora de cierre es menor que la de apertura, termina al día siguiente.</p>
{dias}<button name="accion" value="guardar">Guardar avisos y horarios</button></section></form>
<section class="tarjeta" id="grabacion"><h2>Grabación y detección</h2><p class="ayuda">Al guardar, Frigate se reinicia y deja de grabar por alrededor de un minuto. Si bajás los días, se borra el video más viejo.</p>{grabacion}</section>
<section class="tarjeta" id="telefono"><h2>Teléfono</h2><p class="ayuda">Los avisos llegan a la aplicación ntfy, en este canal. No compartas el nombre: quien lo tenga puede leer los avisos.</p>
<p><code>{html.escape(c["canal"])}</code></p><form method="post"><button class="segundo" name="accion" value="probar">Mandar un aviso de prueba</button></form></section>""", menu)


def pagina_ia():
    try:
        camaras = list(frigate("/api/config")["cameras"])
    except Exception:
        return cartel("Lo que ve la IA", "Frigate no responde o se está reiniciando. Volvé a cargar la página en un minuto.")
    opciones = "".join(f"<option>{html.escape(n)}</option>" for n in camaras)
    menu = """<nav class="menu" aria-label="Secciones"><ul><li><a href="/avisos/ia" aria-current="page">Lo que ve la IA</a></li>
<li><a href="/avisos/caras">Caras</a></li><li><a href="/avisos/">Avisos y horarios</a></li></ul></nav>"""
    return marco("Lo que ve la IA", f"""<section class="tarjeta"><h2>En vivo</h2>
<p class="ayuda">Cada recuadro es algo que la IA reconoció, con su nombre y su seguridad.</p>
<img class="video" id="video" alt="Imagen en vivo con recuadros. Lo detectado está escrito abajo."><p class="ayuda" id="falla"></p>
<p class="resumen" id="resumen" role="status" aria-live="polite">Cargando.</p><ul class="lista" id="detalle" aria-label="Detalle de lo detectado"></ul></section>
<section class="tarjeta"><h2>Opciones</h2><p class="ayuda">Cambian solo lo que se muestra acá, no la grabación ni los avisos.</p>
<div class="fila"><label for="camara">Cámara</label><select id="camara">{opciones}</select></div>
<div class="fila">{llave("voz", "voz", "Que el lector de pantalla anuncie los cambios", True)}</div>
<div class="fila">{llave("movimiento", "movimiento", "Marcar dónde hay movimiento", False)}</div>
<div class="fila">{llave("zonas", "zonas", "Marcar las partes de la imagen que está analizando", False)}</div></section>
<script src="/avisos/ia.js"></script>""", menu)


def pagina_caras():
    try:
        prendido = frigate("/api/config")["face_recognition"]["enabled"]
    except Exception:
        return cartel("Caras", "Frigate no responde o se está reiniciando. Volvé a cargar la página en un minuto.")
    if not prendido:
        return cartel("Caras", "El reconocimiento de caras está apagado. Se prende en Avisos y horarios, en la parte de Grabación.",
                      '<a class="boton" href="/avisos/#grabacion">Ir a prenderlo</a>')
    menu = """<nav class="menu" aria-label="Secciones"><ul><li><a href="/avisos/caras" aria-current="page">Caras</a></li>
<li><a href="/avisos/ia">Lo que ve la IA</a></li><li><a href="/avisos/">Avisos y horarios</a></li></ul></nav>"""
    return marco("Caras", f"""<p role="status" class="mensaje" id="mensaje"></p>
<section class="tarjeta"><h2>Cargar una persona</h2><p class="ayuda">Una sola persona por foto, de frente y con buena luz. Conviene cargar varias. Pedile permiso antes: las fotos quedan solo en esta PC.</p>
<form id="cargar"><div class="fila"><label for="nombre">Nombre</label><input type="text" id="nombre" maxlength="40" autocomplete="off" required></div>
<div class="fila"><label for="fotos">Fotos</label><input type="file" id="fotos" accept="image/*" multiple required></div><button>Cargar fotos</button></form></section>
<section class="tarjeta"><h2>Personas cargadas</h2><p id="vacio">Todavía no hay ninguna.</p><ul class="lista" id="personas"></ul></section>
<section class="tarjeta"><h2>Caras vistas</h2><p id="recortes"></p><p class="ayuda">Frigate guarda recortes de las últimas caras que analiza. Se borran solos a los {DIAS_RECORTES} días.</p>
<a class="boton segundo" href="/faces">Verlos en Frigate</a></section><script src="/avisos/caras.js"></script>""", menu)


def cartel(titulo, texto, boton=""):
    return marco(titulo, f'<section class="tarjeta"><p>{texto}</p>{boton}</section>')


class Web(BaseHTTPRequestHandler):
    def es_admin(self):
        """Le pregunta a Frigate quién es, con la misma sesión del navegador."""
        try:
            with urlopen(Request(FRIGATE_WEB + "/api/profile", headers={"Cookie": self.headers.get("Cookie", "")}), timeout=10) as r:
                return json.load(r).get("role") == "admin"
        except (HTTPError, ValueError):
            return False

    def responder(self, texto, codigo=200, tipo="text/html"):
        b = texto.encode()
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo + "; charset=utf-8", "Content-Length": len(b), "Cache-Control": "no-store",
                     "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/menu.js":
            return self.responder(MENU, tipo="text/javascript")
        if self.path in ESTATICOS:
            with open(os.path.dirname(os.path.abspath(__file__)) + self.path, encoding="utf-8") as f:
                return self.responder(f.read(), tipo=ESTATICOS[self.path])
        try:
            if self.es_admin():
                return self.responder({"/ia": pagina_ia, "/caras": pagina_caras}.get(self.path, lambda: pagina(leer()))())
        except OSError:
            return self.responder(cartel("Un momento", "Frigate se está reiniciando. Volvé a cargar la página en un minuto."), 503)
        self.responder(cartel("Hay que ingresar", "Primero ingresá a las cámaras con un usuario administrador y después volvé acá.",
                              '<a class="boton" href="/login">Ingresar</a>'), 401)

    def do_POST(self):
        try:
            if self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin") or not self.es_admin():
                return self.responder("No permitido", 403)
        except OSError:
            return self.responder(cartel("Un momento", "Frigate se está reiniciando. No se guardó nada."), 503)
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 20000:
            return self.responder("Demasiado grande", 413)
        f, c = parse_qs(self.rfile.read(largo).decode("utf-8", "replace")), leer()
        try:
            if f.get("accion") == ["probar"]:
                mandar(c, "Prueba de las cámaras", "Los avisos funcionan.")
                return self.responder(pagina(c, "Mandé un aviso de prueba."))
            if f.get("accion") == ["grabacion"]:
                datos = cambios_grabacion(f, leer_grabacion())
                if not datos:
                    return self.responder(pagina(c, "No había nada para cambiar."))
                frigate("/api/config/set", "PUT", {"requires_restart": 1, "config_data": datos})
                frigate("/api/restart", "POST", {})
                return self.responder(pagina(c, "Cambios guardados. Frigate se está reiniciando."))
            c = desde_formulario(f, c)
            guardar(c)
            self.responder(pagina(c, "Cambios guardados."))
        except ValueError as x:
            self.responder(pagina(c, f"No se guardó. {x}", True), 400)
        except OSError as x:
            self.responder(pagina(c, f"No se pudo. {x}", True), 502)

    def log_message(self, *a):
        pass


def probar():
    c = json.loads(json.dumps(INICIAL))
    t = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M")  # 2026-12-21 es lunes
    assert en_horario(c, t("2026-12-21 07:00")) and not en_horario(c, t("2026-12-21 18:00"))
    assert en_horario(c, t("2026-12-26 12:59")) and not en_horario(c, t("2026-12-26 13:00"))
    assert not en_horario(c, t("2026-12-27 10:00"))
    c["dias"][0] = {"abierto": True, "desde": "22:00", "hasta": "06:00"}
    c["dias"][1]["abierto"] = False
    assert en_horario(c, t("2026-12-21 23:00")) and en_horario(c, t("2026-12-22 05:59")) and not en_horario(c, t("2026-12-22 06:00"))
    d = t("2026-12-27 10:00").timestamp()
    e = {"start_time": d - 5, "end_time": None, "data": {"top_score": 0.8}}
    assert merece_aviso(c, e, d) and not merece_aviso(c, {**e, "start_time": d - 1}, d)
    assert not merece_aviso(c, {**e, "data": {"top_score": 0.6}}, d) and not merece_aviso({**c, "activo": False}, e, d)
    f = {"segundos": ["5"], "seguridad": ["80"], "pausa": ["0"]}
    for i in range(7):
        f |= {f"desde{i}": ["08:00"], f"hasta{i}": ["17:00"]}
    assert desde_formulario(f, c)["segundos"] == 5 and not desde_formulario(f, c)["activo"]
    for malo in ({"seguridad": ["200"]}, {"desde3": ["ayer"]}, {"abierto2": ["on"], "hasta2": ["08:00"]}):
        try:
            desde_formulario({**f, **malo}, c)
        except ValueError:
            continue
        raise AssertionError(malo)
    g = {"todo": 3, "movimiento": 7, "personas": 30, "sensibilidad": 10, "caras": 0}
    f = {k: [str(v)] for k, v in g.items() if k != "caras"}
    assert cambios_grabacion(f, g) == {}
    assert cambios_grabacion({**f, "personas": ["20"], "sensibilidad": ["30"]}, g) == {
        "record": {"alerts": {"retain": {"days": 20}}, "detections": {"retain": {"days": 20}}},
        "snapshots": {"retain": {"default": 20}}, "motion": {"contour_area": 30}}
    assert cambios_grabacion({**f, "caras": ["on"]}, g) == {"face_recognition": {"enabled": True}}
    assert quien({"sub_label": "Ana_Paz"}) == "Parece Ana Paz" and quien({"sub_label": None}) == "Persona sin reconocer"
    assert recortes_viejos(["1000000000.5-ab-x.webp", "1797946932.2-cd-x.webp", "raro.webp"], 1797946999) == ["1000000000.5-ab-x.webp"]
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    if not os.path.exists(ARCHIVO):
        guardar({**INICIAL, "canal": "aicam-" + secrets.token_urlsafe(12)})
    threading.Thread(target=vigilar, daemon=True).start()
    ThreadingHTTPServer(("", 8972), Web).serve_forever()
