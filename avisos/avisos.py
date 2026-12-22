"""Avisa al teléfono (ntfy) cuando Frigate ve una persona fuera de horario, y sirve la página de configuración."""
import html, json, os, secrets, sys, threading, time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen

FRIGATE = os.environ.get("FRIGATE_URL", "http://frigate:5000")
NTFY = os.environ.get("NTFY_URL", "https://ntfy.sh")
ARCHIVO = os.environ.get("AVISOS_ARCHIVO", "/datos/avisos.json")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
NUMEROS = {  # nombre: (texto, mínimo, máximo)
    "segundos": ("Segundos que tiene que quedarse la persona antes de avisar", 0, 600),
    "seguridad": ("Seguridad mínima de que es una persona, en porcentaje", 50, 99),
    "pausa": ("Minutos de espera entre un aviso y otro de la misma cámara", 0, 240),
}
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


def pedir_eventos(**filtro):
    with urlopen(f"{FRIGATE}/api/events?" + urlencode({"labels": "person", "limit": 100, **filtro}), timeout=10) as r:
        return json.load(r)


def vigilar():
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
                mandar(c, "Persona fuera de horario", f"Cámara {cam}. Apareció a las {hora}.")
                avisados[e["id"]] = ultimo[cam] = estado["aviso"] = ahora
            avisados = {i: h for i, h in avisados.items() if ahora - h < 86400 or i in eventos}
            estado["error"] = ""
        except Exception as x:  # sin red o Frigate reiniciando: se reintenta, el aviso no se pierde
            estado["error"] = str(x)
            print("error:", x, file=sys.stderr, flush=True)
        time.sleep(5)


def desde_formulario(f, c):
    """Devuelve la configuración nueva o levanta ValueError con un texto para mostrar."""
    uno = lambda k: f.get(k, [""])[0]
    nuevo = {**c, "activo": "activo" in f, "dias": []}
    for k, (texto, a, b) in NUMEROS.items():
        if not uno(k).isdecimal() or not a <= int(uno(k)) <= b:
            raise ValueError(f"{texto}: tiene que ser un número entre {a} y {b}.")
        nuevo[k] = int(uno(k))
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


def pagina(c, mensaje=""):
    marca = lambda v: " checked" if v else ""
    cuando = lambda t: datetime.fromtimestamp(t).strftime("%d/%m a las %H:%M") if t else "todavía ninguno"
    bien = estado["frigate"] and time.time() - estado["frigate"] < 60 and not estado["error"]
    dias = "".join(f"""<fieldset><legend>{d}</legend>
<p><input type="checkbox" id="a{i}" name="abierto{i}"{marca(v['abierto'])}> <label for="a{i}">{d}: puede haber gente</label></p>
<p><label for="d{i}">{d} desde</label> <input type="time" id="d{i}" name="desde{i}" value="{v['desde']}" required>
<label for="h{i}">{d} hasta</label> <input type="time" id="h{i}" name="hasta{i}" value="{v['hasta']}" required></p></fieldset>"""
                   for i, (d, v) in enumerate(zip(DIAS, c["dias"])))
    numeros = "".join(f"""<p><label for="{k}">{t}</label><br>
<input type="number" id="{k}" name="{k}" min="{a}" max="{b}" value="{c[k]}" required></p>""" for k, (t, a, b) in NUMEROS.items())
    canal = html.escape(c["canal"])
    return f"""<!DOCTYPE html><html lang="es-AR"><head><meta charset="utf-8"><title>Avisos de las cámaras</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
:root{{color-scheme:light dark}}body{{font:1.1rem/1.5 system-ui;max-width:40rem;margin:auto;padding:1rem}}
input,button{{font:inherit;padding:.5rem}}input[type=checkbox]{{width:1.5rem;height:1.5rem;vertical-align:middle}}
fieldset{{margin:1rem 0}}[role=status]{{font-weight:bold}}</style></head><body><main>
<h1>Avisos de las cámaras</h1><p role="status">{html.escape(mensaje)}</p>
<p>{"El vigilante está funcionando." if bien else "Atención: el vigilante tiene un problema. " + html.escape(estado["error"])}
Último aviso: {cuando(estado["aviso"])}.</p>
<form method="post"><h2>General</h2>
<p><input type="checkbox" id="activo" name="activo"{marca(c['activo'])}> <label for="activo">Avisar cuando haya una persona fuera de horario</label></p>
{numeros}<h2>Horario en que puede haber gente</h2>
<p>Fuera de estas horas llega un aviso. Si un día queda sin marcar, avisa todo el día. Si la hora de cierre es menor que la de apertura, termina al día siguiente.</p>
{dias}<p><button name="accion" value="guardar">Guardar cambios</button></p></form>
<h2>Teléfono</h2><p>Los avisos llegan a la aplicación ntfy, en el canal <code>{canal}</code>. No compartas ese nombre: quien lo tenga puede leer los avisos.</p>
<form method="post"><button name="accion" value="probar">Mandar un aviso de prueba</button></form></main></body></html>"""


class Web(BaseHTTPRequestHandler):
    def permitido(self):
        # solo se llega por "tailscale serve", que pone quién es; sin eso no se entra
        return bool(self.headers.get("Tailscale-User-Login")) and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin")

    def responder(self, texto, codigo=200):
        b = texto.encode()
        self.send_response(codigo)
        for k, v in {"Content-Type": "text/html; charset=utf-8", "Content-Length": len(b), "Cache-Control": "no-store",
                     "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        # un enlace desde otra página es navegación normal; el control de origen importa al guardar
        self.responder(pagina(leer())) if self.headers.get("Tailscale-User-Login") else self.responder("No permitido", 403)

    def do_POST(self):
        if not self.permitido():
            return self.responder("No permitido", 403)
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 20000:
            return self.responder("Demasiado grande", 413)
        f, c = parse_qs(self.rfile.read(largo).decode("utf-8", "replace")), leer()
        try:
            if f.get("accion") == ["probar"]:
                mandar(c, "Prueba de las cámaras", "Los avisos funcionan.")
                return self.responder(pagina(c, "Mandé un aviso de prueba."))
            c = desde_formulario(f, c)
            guardar(c)
            self.responder(pagina(c, "Cambios guardados."))
        except ValueError as x:
            self.responder(pagina(c, f"No se guardó. {x}"), 400)
        except OSError as x:
            self.responder(pagina(c, f"No se pudo. {x}"), 502)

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
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    if not os.path.exists(ARCHIVO):
        guardar({**INICIAL, "canal": "aicam-" + secrets.token_urlsafe(12)})
    threading.Thread(target=vigilar, daemon=True).start()
    ThreadingHTTPServer(("", 8972), Web).serve_forever()
