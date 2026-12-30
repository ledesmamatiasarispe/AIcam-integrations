"""Páginas de todos los días: cámaras en vivo, historial, grabaciones, cuenta e ingreso."""
import html, json, os, re, sys, time
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode
from urllib.request import Request, urlopen
import aprender, buscar, oido, opinion, pisos, ronda
from ingreso import PERMISOS
from marco import acceso, ajustes, cartel, llave, manda, marco, opciones
from motor import OTROS

MOTOR = os.environ.get("MOTOR_URL", "http://motor:5000")
QUE = {"person": "Persona", "car": "Auto", "dog": "Perro", "cat": "Gato", "bicycle": "Bicicleta", "motorcycle": "Moto", "bus": "Colectivo", "truck": "Camión", "bird": "Pájaro", "backpack": "Mochila", "handbag": "Cartera", "suitcase": "Valija"} | {k: v[0] for k, v in oido.SONIDOS.items()}
UNO = {"person": "una persona", "car": "un auto", "dog": "un perro", "cat": "un gato", "bicycle": "una bicicleta", "motorcycle": "una moto", "bus": "un colectivo", "truck": "un camión", "bird": "un pájaro", "backpack": "una mochila", "handbag": "una cartera", "suitcase": "una valija"}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
POR_PAGINA, RATO = 30, 300  # detecciones por página; segundos de cada pedazo de grabación
MODOS = {"horario": ("Según los horarios", "Avisa si hay una persona fuera de los horarios que elegiste."), "casa": ("Estoy en casa", "Estás en casa: no avisa, salvo en los lugares del piso que elegiste. Pasadas 12 horas vuelve solo a los horarios."),
         "afuera": ("Me voy", "No hay nadie: avisa a cualquier hora, hasta que lo cambies.")}
PARTES = {"todo": ("Toda la imagen", 0, 1, 0, 1)} | {f"{v}{l}": (f"{tv} {tl}".strip().capitalize() or "En el centro", l / 3, (l + 1) / 3, v / 3, (v + 1) / 3)
                                                  for v, tv in enumerate(("arriba", "", "abajo")) for l, tl in enumerate(("a la izquierda", "", "a la derecha"))}
GRUPOS = {"personas": ("person",), "animales": ("dog", "cat", "bird"), "vehículos": ("car", "bicycle", "motorcycle", "bus", "truck"), "bolsos": ("backpack", "handbag", "suitcase"), "sonidos": tuple(oido.SONIDOS)}
PERIODOS = {1: "Hoy", 7: "Últimos 7 días", 30: "Últimos 30 días"}
RAPIDO = {1: "1 hora, en medio minuto", 4: "4 horas, en 2 minutos", 12: "12 horas, en 2 minutos"}


def motor(ruta, metodo="GET", datos=None, espera=20):
    with urlopen(Request(MOTOR + "/api/" + ruta, datos, method=metodo), timeout=espera) as r:
        return json.load(r)


def titulos():
    return {n: c["titulo"] for n, c in motor("estado")["camaras"].items()}


def dura(segundos):
    s = max(round(segundos), 1)
    if s >= 3600:  # con horas, los segundos no dicen nada
        h, m = divmod(round(s / 60), 60)
        return f"{h} hora{'s' * (h != 1)}" + f" y {m} minuto{'s' * (m != 1)}" * bool(m)
    m, s = divmod(s, 60)
    minutos = f"{m} minuto{'s' * (m != 1)}"
    return f"{s} segundo{'s' * (s != 1)}" if not m else minutos if not s else f"{minutos} y {s} segundo{'s' * (s != 1)}"


def dia_en_palabras(d, hoy=None):
    hace = ((hoy or datetime.now()).date() - d.date()).days
    return {0: "Hoy, ", 1: "Ayer, "}.get(hace, "") + f"{DIAS[d.weekday()]} {d:%d/%m}"


def contar(e, camaras):
    """Una detección en una línea: qué, dónde, cuándo."""
    nombre = f", parece {e['sub_label'].replace('_', ' ')}" if e["sub_label"] else ""
    tiempo = f"duró {dura(e['end_time'] - e['start_time'])}" if e["end_time"] else "sigue ahí"
    zonas = f" ({', '.join(e['zonas'])})" if e.get("zonas") else ""
    return f"{QUE.get(e['label'], e['label'])}{nombre}. {camaras.get(e['camera'], e['camera'])}{zonas}, {datetime.fromtimestamp(e['start_time']):%H:%M}, {tiempo}."


def seguridad(e):
    """Vacío si no quedó registrada."""
    return f"{round(e['data']['top_score'] * 100)} %" if e["data"]["top_score"] else ""


def razon(e):
    """Por qué se guardó, solo con lo que quedó registrado."""
    que = f"se oyó algo parecido a {oido.SONIDOS[e['label']][1]}" if e["label"] in oido.SONIDOS else f"se reconoció {UNO.get(e.get('era') or e['label'], e['label'])}"
    partes = [f"Se guardó porque {que}{', con ' + seguridad(e) + ' de seguridad' if seguridad(e) else ''}.", "Después se descartó." if e["descartada"] else "", e["data"]["description"], "Está guardada para siempre." if e["guardado"] else ""]
    return " ".join(filter(None, partes))


def aviso(e):
    """Si correspondía avisar. Que el aviso haya salido se anota desde el 29/12/2026: sin esa anotación no hay que dar nada por hecho."""
    if aprender.hacer("SELECT 1 FROM avisados WHERE id = ?", e["id"]):
        return "Salió un aviso por esto."
    if e["label"] in oido.SONIDOS:
        return "Los sonidos avisan solo si los elegiste en Avisos y horarios. No hay registro de que se haya mandado un aviso."
    if e["label"] in OTROS:
        return "Esto se registra en el Historial, pero nunca avisa."
    if e["label"] != "person":
        return "Los animales y los vehículos no avisan, salvo que los hayas pedido en Avisarme si aparece. No hay registro de que se haya mandado un aviso."
    if e.get("avisa") is None:
        return "No quedó registrado si por el lugar correspondía avisar, ni si se mandó un aviso."
    return ("Por el lugar donde estaba, correspondía avisar. También cuentan el horario, la segunda mirada y los demás ajustes de avisos." if e["avisa"] else "Pasó solo por lugares pintados: avisa si en alguno no podía haber gente a esa hora y la segunda mirada confirmó que era una persona." if e.get("zonas") else "Por el lugar donde estaba, no correspondía avisar.") + " No hay registro de que se haya mandado un aviso."


def fecha(t):
    return f"{DIAS[datetime.fromtimestamp(t).weekday()]} {datetime.fromtimestamp(t):%d/%m}"


def conserva(c):
    """Por qué se conserva un rato de video, según el motor."""
    if not c["hay"]:
        return "No hay video grabado de ese rato."
    if c["guardado"] == "todo":
        return "El video está guardado para siempre."
    que = ", ".join(QUE.get(q, q).lower() for q in c["que"])
    texto = {"todo": "todo, por la grabación continua", "movimiento": "las partes con movimiento", "personas": f"las partes con detecciones ({que})"}
    motivos = [f"{texto[k]}, hasta el {fecha(t)}" for k, t in c["motivos"] if t > time.time()]
    return ("Una parte del video está guardada para siempre. Del resto se conserva: " if c["guardado"] else "Del video se conserva: ") * bool(motivos) + ("; ".join(motivos) + ". Si falta lugar en el disco, puede borrarse antes." if motivos else "El video ya cumplió su plazo y está por borrarse.")


def ingreso(a="", falla=""):
    return marco("Ingresar a las cámaras", f"""<section class="tarjeta"><p role="alert" class="mensaje mal">{html.escape(falla)}</p>
<form method="post" action="/login"><input type="hidden" name="a" value="{html.escape(a)}">
<div class="fila"><label for="usuario">Usuario</label><input type="text" id="usuario" name="usuario" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="60" required autofocus></div>
<div class="fila"><label for="clave">Clave</label><input type="password" id="clave" name="clave" autocomplete="current-password" maxlength="200" required></div>
<button>Ingresar</button></form></section>""", ingreso=False)


def camaras_en_vivo(q, modo="horario", hasta=None):
    """modo: el que está puesto, o vacío si los avisos están apagados. hasta: cuándo se vence."""
    todas = motor("estado")["camaras"]
    ultimo = motor("events?" + urlencode({"limit": 1, "descartadas": 0, "labels": ",".join(oido.ALERTAS)}))
    if ultimo:
        e = ultimo[0]
        ultimo = f'<a href="/historial/ver?{urlencode({"id": e["id"]})}">Lo último: {html.escape(contar(e, titulos()))} {dia_en_palabras(datetime.fromtimestamp(e["start_time"])).split(",")[0]}</a>'
    faltan = motor("filtros")["sinver"]
    faltan = f'<p class="ultimo"><a href="/historial?sinver=1">{faltan} {"alerta" if faltan == 1 else "alertas"} sin ver</a></p>' if faltan else ""
    pendientes = "".join(f'<li><a href="/historial/ver?{urlencode({"id": p["id"]})}">{html.escape(p["titulo"])}, a las {datetime.fromtimestamp(p["desde"]):%H:%M}</a></li>' for p in aprender.hacer("SELECT * FROM sin_confirmar ORDER BY desde DESC")) if manda() else ""
    pendientes = f'<section class="tarjeta"><h2>Avisos sin confirmar</h2><ul class="lista">{pendientes}</ul></section>' if pendientes else ""
    botones = "".join(f'<button class="segundo" name="modo" value="{k}" aria-pressed="{str(k == modo).lower()}">{t}</button>' for k, (t, _) in MODOS.items())
    dice = f"Estás en casa: no avisa. Vuelve solo a los horarios a las {datetime.fromtimestamp(hasta):%H:%M}." if modo == "casa" and hasta else MODOS[modo][1] if modo else ""
    modos = f"""<section class="tarjeta"><h2>Avisos</h2><p role="status" class="{"mensaje" if "hecho" in q else ""}">{dice if modo else 'Los avisos están apagados.' + ' Se prenden en <a href="/avisos/">Avisos y horarios</a>.' * manda()}</p>{f'<form method="post" class="botones">{botones}</form>' if modo and manda() else ""}</section>"""
    lugares = "".join(f'<li><a href="/lugares/ver?id={l["id"]}">{html.escape(l["nombre"])}: {html.escape(aprender.como_esta(l, time.time()))}</a></li>' for l in aprender.como_dict("SELECT * FROM lugares ORDER BY nombre"))
    lugares = f'<section class="tarjeta"><h2>Lugares</h2><ul class="lista">{lugares}</ul></section>' if lugares else ""
    lista = "".join(f"""<li data-camara="{n}"{"" if c["bien"] else ' class="caida"'}><a href="/camara?{urlencode({"c": n})}"><span class="cuadro"><img class="video" alt="" width="640" height="360"><span class="marcas" aria-hidden="true"></span></span><h2>{html.escape(c["titulo"])}</h2></a>
<p class="ve">Cargando…</p><p class="ayuda ronda"></p></li>""" for n, c in todas.items() if not c.get("apagada"))
    return marco("Cámaras", f'<p class="ayuda" id="salud"></p>{pendientes}{modos}<p class="ultimo">{ultimo or "Todavía no hay alertas."}</p>{faltan}{lugares}{llave("recuadros", "recuadros", "Mostrar recuadros en lo que ve la IA", False)}<ul class="camaras">{lista}</ul><script type="module" src="/avisos/camaras.js"></script>', "/",
                 h1='<span role="status" id="casa">Cámaras</span>')


def una_camara(q):
    todas, n = motor("estado")["camaras"], q.get("c", "")
    if n not in todas:
        return cartel("Cámara", "No existe esa cámara.", '<a class="boton" href="/">Ver las cámaras</a>')
    # el orden es el de lectura: arriba, izquierda, abajo, derecha
    mover = f"""<section class="tarjeta mover"><h2>Mover la cámara</h2>
<div class="mando" id="mando">{"".join(f'<button type="button" class="segundo" data-tecla="{t}" data-x="{x}" data-y="{y}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg>{texto}</button>'
                                 for t, texto, x, y in (("w", "Arriba", 0, .5), ("a", "Izquierda", -.5, 0), ("s", "Abajo", 0, -.5), ("d", "Derecha", .5, 0)))}</div>
<p class="ayuda">Un toque mueve un poco; si mantenés apretado, sigue. También con las teclas W, A, S y D. A los 5 minutos vuelve sola a lo suyo.</p>
<p role="status" class="mensaje mal" id="falla"></p></section>""" if todas[n]["mueve"] and manda() else ""
    hablar = """<section class="tarjeta"><h2>Hablar por la cámara</h2>
<p class="ayuda">Tocá el botón, esperá el tono y hablá. Tocalo otra vez para mandar el mensaje. Dura hasta 30 segundos, y al llegar ahí se manda solo. El sistema sabe si el mensaje llegó a la cámara, no si alguien lo escuchó.</p>
<p class="botones"><button type="button" id="hablar">Empezar a hablar</button><button type="button" class="segundo" id="callar" hidden>Cancelar sin mandar</button></p>
<p class="ayuda" id="cuanto" aria-hidden="true"></p><p class="ve" role="status" id="dicho"></p></section>""" if todas[n]["habla"] and manda() else ""
    otras = "".join(f'<li><a href="/camara?{urlencode({"c": k})}">{html.escape(c["titulo"])}</a></li>' for k, c in todas.items() if k != n)
    hoy = datetime.combine(datetime.now(), datetime.min.time())
    linea = f"""<section class="tarjeta">{linea_de_tiempo(n, "Línea de tiempo de hoy", hoy, "h2")}<p><a href="/historial?{urlencode({"camara": n, "dia": f"{hoy - timedelta(days=1):%Y-%m-%d}"})}">Ver la de ayer</a></p></section>"""
    return marco(todas[n]["titulo"], f"""<div class="{"dos" if mover else ""}"><section class="tarjeta" id="vivo" data-camara="{n}" aria-label="En vivo"><div class="cuadro"><img class="video" id="foto" alt="" width="1280" height="720"></div>
<p class="ve" id="resumen" role="status">Cargando…</p><p class="ayuda" id="ronda"></p>
<p class="botones"><a class="boton segundo" href="/historial?{urlencode({"camara": n})}">Ver su historial</a><a class="boton segundo" href="/grabaciones?{urlencode({"camara": n})}">Ver sus grabaciones</a></p></section>{mover}</div>
{hablar}{linea}<nav class="tarjeta" aria-labelledby="otras"><h2 id="otras">Otras cámaras</h2><ul class="fichas">{otras}</ul></nav><script type="module" src="/avisos/camara.js"></script><script type="module" src="/avisos/linea.js"></script>""", "/", volver=("/", "Cámaras"))


def linea_de_tiempo(camara, titulo, dia, nivel="h3"):
    """Movimiento y alertas de un día en una cámara, con un punto por cada cosa que no es alerta: el resumen en palabras, el gráfico y la lista por hora."""
    inicio, fin = dia.timestamp(), (dia + timedelta(days=1)).timestamp()
    d = motor(f"linea/{camara}?" + urlencode({"desde": inicio, "hasta": fin}))
    if not any(d["grabado"]) and not d["eventos"]:
        return f'<{nivel}>{html.escape(titulo)}</{nivel}><p class="ayuda">Ese día no hay nada grabado ni detectado.</p>'
    n = len(d["grabado"])  # 96 cuartos de hora; el día que cambia la hora, más o menos
    cual = lambda t: min(int((t - inicio) // 900), n - 1)
    alertas, otros = ([e for e in d["eventos"] if (e["que"] in oido.ALERTAS) == si] for si in (True, False))
    cuales = lambda es: ", ".join(dict.fromkeys(QUE.get(e["que"], e["que"]).lower() for e in es))
    varios = lambda v, uno, mas: f"{v} {uno if v == 1 else mas}"
    # con texto propio en cada renglón: el color no es lo único que los distingue
    fondo = "".join(f'<rect class="hay" x="{k * 10}" y="0" width="10" height="40"/>' for k, v in enumerate(d["grabado"]) if v)
    barras = "".join(f'<rect x="{k * 10 + 1}" y="{40 - alto:.1f}" width="8" height="{alto:.1f}"/>' for k, v in enumerate(d["movido"]) if v and (alto := max(40 * min(v / 900, 1), 3)))
    marcas = lambda es: "".join(f'<rect x="{x:.1f}" y="4" width="{max((min(e["hasta"], fin) - e["desde"]) / 90, 4):.1f}" height="32"/>' for e in es if (x := (e["desde"] - inicio) / 90) is not None)
    puntos = "".join(f'<path d="M{(e["desde"] - inicio) / 90:.1f} 20h.01"/>' for e in otros)  # una raya de nada con punta redonda: no se deforma al estirar el dibujo
    tira = lambda clase, texto, dibujo: f'<div class="tira {clase}"><span>{texto}</span><svg viewBox="0 0 {n * 10} 40" preserveAspectRatio="none">{fondo}{dibujo}</svg></div>'
    ratos, horas = [], []
    for k in range(n):
        es = [e for e in d["eventos"] if cual(e["desde"]) == k]
        ratos.append([round(d["movido"][k] / 60), [f'{QUE.get(e["que"], e["que"])} {datetime.fromtimestamp(e["desde"]):%H:%M}' for e in es], bool(d["grabado"][k])])
    for h in range(24):
        a = dia.replace(hour=h)
        ks = [k for k in range(n) if datetime.fromtimestamp(inicio + k * 900).hour == h]
        minutos, al, ot = round(sum(d["movido"][k] for k in ks) / 60), [e for e in alertas if cual(e["desde"]) in ks], [e for e in otros if cual(e["desde"]) in ks]
        partes = [x for x in (minutos and f"{varios(minutos, 'minuto', 'minutos')} de movimiento", al and varios(len(al), "alerta", "alertas"), ot and f"{varios(len(ot), 'punto', 'puntos')} sin alerta: {cuales(ot)}") if x]
        if partes:
            ir = ("/historial?" + urlencode({"camara": camara, "dia": f"{dia:%Y-%m-%d}", "de": f"{h:02d}:00", "a": f"{h + 1:02d}:00" if h < 23 else "", **({"que": "todo"} if ot else {})})) if al or ot else "/grabaciones?" + urlencode({"camara": camara, "dia": f"{dia:%Y-%m-%d}", "hora": f"{h:02d}:00"})
            horas.append((minutos, h, f'<li><a href="{html.escape(ir)}">A las {h}: {", ".join(partes)}</a></li>'))
    total = sum(d["movido"])
    mas = max(horas, default=(0, 0))
    resumen = f"""{f"Hubo movimiento durante {dura(total)}" if total else "No hubo movimiento"}, {varios(len(alertas), "alerta", "alertas") if alertas else "ninguna alerta"}{f" y {varios(len(otros), 'punto', 'puntos')} sin alerta ({cuales(otros)})" if otros else ""}.{f" La hora con más movimiento fue la de las {mas[1]}." if mas[0] else ""}"""
    eje = "".join(f'<span style="left:{h / .24:.2f}%">{h}</span>' for h in (0, 6, 12, 18, 24))
    return f"""<{nivel}>{html.escape(titulo)}</{nivel}><p>{resumen}</p>
<div class="linea" aria-hidden="true" data-camara="{camara}" data-dia="{dia:%Y-%m-%d}" data-ratos="{html.escape(json.dumps(ratos, ensure_ascii=False))}">{tira("mueve", "Movimiento", barras)}{tira("alertas", "Alertas", marcas(alertas))}{tira("puntos", "Sin alerta", puntos)}<div class="eje">{eje}</div><p class="ayuda dice">Tocá un momento para ver qué hubo. Sin fondo: no hay grabación.</p></div>
{f'<details class="filtro"><summary>Hora por hora<span class="oculto">, {html.escape(titulo)}</span></summary><ul class="lista">{"".join(x for *_, x in horas)}</ul></details>' if horas else ""}"""


def un_dia(texto):
    try:
        return datetime.strptime(texto, "%Y-%m-%d")
    except ValueError:
        return None


def una_hora(texto):
    try:
        return f"{datetime.strptime(texto, '%H:%M'):%H:%M}"
    except ValueError:
        return ""


def filtros(q):
    """Los filtros del Historial que hay en q, para poder volver a la misma lista."""
    return urlencode({k: q[k] for k in ("camara", "que", "quien", "zona", "dia", "de", "a", "sinver", "descartadas", "antes") if q.get(k)})


def historial(q):
    camaras, hay = titulos(), motor("filtros")
    quien, zona, de, a = q.get("quien", ""), q.get("zona", ""), una_hora(q.get("de", "")), una_hora(q.get("a", ""))
    camara, que, dia = q.get("camara", ""), q.get("que", ""), un_dia(q.get("dia", ""))
    pedido = {"limit": POR_PAGINA + 1}
    if camara in camaras:
        pedido["cameras"] = camara
    if que in QUE:
        pedido["labels"] = que
    elif que != "todo" and not quien:  # un nombre puede ser de una cosa, y ya es un pedido puntual
        pedido["labels"] = ",".join(oido.ALERTAS)
    if quien in hay["nombres"]:
        pedido["sub_labels"] = quien
    if zona in hay["zonas"]:
        pedido["zona"] = zona
    pedido |= {k: v for k, v in (("de", de), ("a", a), ("sinver", int("sinver" in q))) if v}
    if "descartadas" not in q:
        pedido["descartadas"] = 0
    if dia:
        pedido |= {"after": dia.timestamp(), "before": (dia + timedelta(days=1)).timestamp()}
    try:
        pedido["before"] = float(q["antes"])
    except (KeyError, ValueError):
        pass
    lista = motor("events?" + urlencode(pedido))
    grupos = {}
    for e in lista[:POR_PAGINA]:
        grupos.setdefault(dia_en_palabras(datetime.fromtimestamp(e["start_time"])), []).append(e)
    vuelta = {"v": v} if (v := filtros(q)) else {}
    renglon = lambda e: (f'<li{" class=descartada" if e["descartada"] else ""}><a href="/historial/ver?{html.escape(urlencode({"id": e["id"], **vuelta}))}"><img src="/api/events/{e["id"]}/thumbnail.jpg" alt="" loading="lazy" width="72" height="72">'
                         f'<span>{"" if e["revisado"] or e["label"] not in oido.ALERTAS else "<strong>Sin ver.</strong> "}{html.escape(contar(e, camaras))} {html.escape(razon(e))}</span></a></li>')
    cuerpo = "".join(f'<section class="tarjeta"><h2>{d}</h2><ul class="hechos">{"".join(map(renglon, es))}</ul></section>' for d, es in grupos.items())
    mas = ""
    if len(lista) > POR_PAGINA:
        mas = f'<p><a class="boton segundo" href="/historial?{html.escape(urlencode({**q, "antes": lista[POR_PAGINA - 1]["start_time"]}))}">Ver más viejas</a></p>'
    filtrado = [x for x in (camaras.get(camara), QUE.get(que) or que == "todo" and "también lo que no es alerta", quien in hay["nombres"] and quien.replace("_", " "), zona in hay["zonas"] and zona, dia and dia_en_palabras(dia), de and f"desde las {de}", a and f"hasta las {a}", "sinver" in q and "sin ver", "descartadas" in q and "con lo descartado") if x]
    elegir = lambda id, texto, todos, valores, elegido: f'<div class="fila"><label for="{id}">{texto}</label><select id="{id}" name="{id}">{opciones([("", todos), *((v, v.replace("_", " ")) for v in valores)], elegido)}</select></div>' if valores else ""
    # solo sin otros filtros: marca todo, no lo que se está mostrando
    marcar = f'<form method="post"><input type="hidden" name="hasta" value="{lista[0]["start_time"]}"><button class="segundo" name="accion" value="vistos">Marcar todo como visto</button></form>' if manda() and hay["sinver"] and lista and "antes" not in q and all(x == "sin ver" for x in filtrado) else ""
    el_dia = dia or datetime.combine(datetime.now(), datetime.min.time())
    lineas = "" if "antes" in q else f'''<section class="tarjeta"><h2>Línea de tiempo, {dia_en_palabras(el_dia).lower()}</h2>{"".join(linea_de_tiempo(n, t, el_dia) for n, t in camaras.items() if camara in ("", n) or camara not in camaras)}</section><script type="module" src="/avisos/linea.js"></script>'''
    hoy = datetime.now()
    accesos = "".join(f'<a class="boton segundo" href="/historial?{ir}"{" aria-current=true" if filtros(q) == ir else ""}>{t}</a>' for ir, t in (("sinver=1", f'Sin ver: {hay["sinver"]}'), (f"dia={hoy:%Y-%m-%d}", "Hoy"), (f"dia={hoy - timedelta(days=1):%Y-%m-%d}", "Ayer")) if ir != "sinver=1" or hay["sinver"])
    return marco("Historial", f"""<p role="status" class="mensaje">{"Listo, quedó todo como visto." if q.get("hecho") == "vistos" else ""}</p><p class="botones">{accesos}</p>{buscador()}<details class="filtro"><summary>Filtrar{html.escape(": " + ", ".join(filtrado)) if filtrado else ""}</summary><form>
<div class="fila"><label for="camara">Cámara</label><select id="camara" name="camara">{opciones([("", "Todas"), *camaras.items()], camara)}</select></div>
<div class="fila"><label for="que">Qué se vio</label><select id="que" name="que">{opciones([("", "Alertas: personas, ruidos fuertes y voces"), ("todo", "Todo, también lo que no es alerta"), *((k, v) for k, v in QUE.items() if k not in OTROS or k == que or k in hay.get("tipos", []))], que)}</select></div>
{elegir("quien", "Nombre reconocido", "Cualquiera", hay["nombres"], quien)}{elegir("zona", "Lugar pintado", "Todos", hay["zonas"], zona)}
<div class="fila"><label for="dia">Día (vacío: todos)</label><input type="date" id="dia" name="dia" value="{dia.strftime("%Y-%m-%d") if dia else ""}"></div>
<div class="fila"><label for="de">Desde qué hora del día</label><input type="time" id="de" name="de" value="{de}"></div>
<div class="fila"><label for="a">Hasta qué hora del día</label><input type="time" id="a" name="a" value="{a}"></div>
<div class="fila">{llave("sinver", "sinver", "Solo lo que falta ver", "sinver" in q)}</div>
<div class="fila">{llave("descartadas", "descartadas", "Mostrar también lo que la IA descartó", "descartadas" in q)}</div>
<p class="botones"><button>Aplicar</button>{'<a class="boton segundo" href="/historial">Quitar filtros</a>' if filtrado else ""}</p></form></details>
{cuerpo or f'<p class="vacio">{"No hay nada con esos filtros." if filtrado else "Todavía no hay alertas. Acá van a aparecer las personas, los ruidos fuertes y la gente hablando. Lo demás queda como un punto en la línea de tiempo."}</p>'}{mas}{marcar}{lineas}
<nav class="tarjeta" aria-labelledby="mas"><h2 id="mas">Más del historial</h2><ul class="lista"><li><a href="/guardados">Lo guardado para siempre</a></li><li><a href="/casos">Casos: los videos y las fotos de un mismo hecho, juntos</a></li><li><a href="/estadisticas">Estadísticas</a></li>{'<li><a href="/repaso">Repaso: contestar si acertó, para que aprenda</a></li>' if manda() else ""}</ul></nav>""", "/historial")


def tabla(titulo, columnas, filas):
    """filas: [(nombre, dirección o vacío, valores…)]."""
    nombre = lambda t, ir: f'<a href="{html.escape(ir)}">{html.escape(t)}</a>' if ir else html.escape(t)
    return f"""<table class="datos"><caption>{html.escape(titulo)}</caption><thead><tr>{"".join(f'<th scope="col">{html.escape(c)}</th>' for c in columnas)}</tr></thead>
<tbody>{"".join(f'<tr><th scope="row">{nombre(t, ir)}</th>{"".join(f"<td>{html.escape(str(v))}</td>" for v in valores)}</tr>' for t, ir, *valores in filas)}</tbody></table>"""


def barras(datos):
    """Columnas desde cero, para adornar: los números están en la tabla. datos: [(nombre, cantidad, texto del eje o vacío)]."""
    mayor, n = max(v for _, v, _ in datos), len(datos)
    medio = next(p * 10 ** k for k in range(9) for p in (1, 2, 5) if 2 * p * 10 ** k >= mayor)
    dibujo = "".join(f'<g><title>{html.escape(t)}: {v}</title><rect class="hueco" x="{k / n:.3%}" width="{1 / n:.3%}" height="100%"/><rect x="{(k + .2) / n:.3%}" y="{1 - v / medio / 2:.2%}" width="{.6 / n:.3%}" height="{v / medio / 2:.2%}"/></g>' for k, (t, v, _) in enumerate(datos))
    eje = "".join(f'<span style="left:{(k + .5) / n:.2%}">{html.escape(x)}</span>' for k, (*_, x) in enumerate(datos) if x)
    return f"""<div class="barras" aria-hidden="true"><div class="escala"><span>{2 * medio}</span><span>{medio}</span><span>0</span></div>
<svg>{"".join(f'<line x2="100%" y1="{y}" y2="{y}"/>' for y in ("0%", "50%", "100%"))}{dibujo}</svg><div class="eje">{eje}</div></div>"""


def estadisticas(q):
    camaras, ahora = titulos(), datetime.now()
    camara = q.get("camara") if q.get("camara") in camaras else ""
    dias = next((n for n in PERIODOS if str(n) == q.get("dias")), 7)
    d = motor("estadisticas?" + urlencode({"camara": camara, "dias": dias}))
    corto = lambda x: f"{DIAS[x.weekday()]} {x:%d/%m}"
    ir = lambda **f: "/historial?" + urlencode({k: v for k, v in {"camara": camara, "dia": f"{ahora:%Y-%m-%d}" if dias == 1 else "", **f, "que": f.get("que", "todo")}.items() if v})
    total, inicio = sum(d["que"].values()), d["inicio"] and datetime.fromtimestamp(d["inicio"])
    cuando, anterior = ("hoy", "ayer hasta esta misma hora") if dias == 1 else (f"en los últimos {dias} días", f"los {dias} días anteriores, hasta esta misma hora")
    varias = lambda v: f"{v} {'detección' if v == 1 else 'detecciones'}"
    suma = lambda de, grupo: sum(de.get(x, 0) for x in GRUPOS[grupo])
    cambio = lambda v, antes: f"{abs(v - antes)} {'más' if v > antes else 'menos'}" if v != antes else "igual"
    formulario = f"""<form class="renglon"><p><label for="camara">Cámara</label><select id="camara" name="camara">{opciones([("", "Todas"), *camaras.items()], camara)}</select></p>
<p><label for="dias">Período</label><select id="dias" name="dias">{opciones(PERIODOS.items(), dias)}</select></p><button>Ver</button></form>"""
    if inicio is None:
        return marco("Estadísticas", formulario + '<p class="vacio">Todavía no hay datos. Cuando las cámaras graben y detecten algo, acá vas a ver las cuentas.</p>', "/historial", volver=("/historial", "Historial"))
    primero = max(datetime.fromtimestamp(d["desde"]), datetime.combine(inicio, datetime.min.time()))
    por_dia = [(x, d["dias"].get(f"{x:%Y-%m-%d}", 0)) for k in range((ahora - primero).days + 1) if (x := primero + timedelta(days=k))]
    por_hora = [(h, d["horas"].get(f"{h:02d}", 0)) for h in range(24)]

    def mas(datos, uno, varios, decir):
        """Lo que tuvo más; con muchos empatados no se destaca ninguno."""
        mayor = max(v for _, v in datos)
        cuales = [decir(x) for x, v in datos if v == mayor]
        return "" if len(cuales) > 3 else f" {uno if len(cuales) == 1 else varios} {' y '.join([', '.join(cuales[:-1])] * (len(cuales) > 1) + cuales[-1:])}, con {varias(mayor)}{' cada vez' * (len(cuales) > 1)}."
    partes = [f"{suma(d['que'], g) or 'ninguna'} de {g}" for g in GRUPOS if g != "bolsos" or suma(d['que'], g)]
    cuentas = f"Hubo {varias(total)} {cuando}: {', '.join(partes[:-1])} y {partes[-1]}." if total else f"No hubo detecciones {cuando}."
    picos = (mas(por_dia, "El día con más actividad fue el", "Los días con más actividad fueron el", corto) if len(por_dia) > 1 else "") + mas(por_hora, "La hora con más actividad fue la de las", "Las horas con más actividad fueron las de las", str) if total else ""
    if d["antes"] is not None:
        antes, gente, gente_antes = sum(d["antes"].values()), suma(d["que"], "personas"), suma(d["antes"], "personas")
        compara = f"Comparado con {anterior}: {varias(total)} contra {antes}, {cambio(total, antes)}. De personas, {gente} contra {gente_antes}, {cambio(gente, gente_antes)}."
    elif d["inicio"] > d["antes_desde"]:
        compara = f"Solo hay datos desde el {corto(inicio)}, así que todavía no se puede comparar con {'ayer' if dias == 1 else f'los {dias} días anteriores'}."
    else:
        compara = f"No se puede comparar con {'ayer' if dias == 1 else f'los {dias} días anteriores'}: faltan datos de esos días o de alguna cámara."
    datos = lambda resumen, *t: f'<details class="filtro"><summary>{resumen}</summary>{tabla(*t)}</details>'
    donde = f", {camaras[camara]}" if camara else ""
    cuerpo = f"""<section class="tarjeta"><h2>Resumen{html.escape(donde)}</h2><p class="ve">{cuentas}{picos}</p><p>{compara}</p>
<p class="ayuda">Son detecciones, no personas distintas: la misma persona puede contarse más de una vez. Lo que la IA descartó no cuenta.</p>
{datos("Qué se detectó, en una tabla", f"Detecciones por tipo, {cuando}{donde}", ("Qué", "Detecciones"), [(QUE.get(k, k), ir(que=k) if k in QUE else "", v) for k, v in sorted(d["que"].items(), key=lambda x: -x[1])]) if total else ""}</section>"""
    if total and len(por_dia) > 1:
        salto = 1 if len(por_dia) < 9 else 7
        cuerpo += f"""<section class="tarjeta"><h2>Detecciones por día</h2>{barras([(corto(x), v, f"{x:%d/%m}" if (len(por_dia) - 1 - k) % salto == 0 else "") for k, (x, v) in enumerate(por_dia)])}
{datos("Por día, en una tabla", f"Detecciones por día{donde}", ("Día", "Detecciones"), [(corto(x), v and ir(dia=f"{x:%Y-%m-%d}"), v) for x, v in por_dia])}</section>"""
    if total:
        cuerpo += f"""<section class="tarjeta"><h2>Detecciones por hora del día</h2>{barras([(f"A las {h}", v, "" if h % 6 else str(h)) for h, v in por_hora])}
{'<p class="ayuda">En la tabla, cada hora lleva al historial de esa hora en todos los días guardados.</p>' if dias > 1 else ""}
{datos("Por hora, en una tabla", f"Detecciones por hora del día, {cuando}{donde}", ("Hora", "Detecciones"), [(f"{h} a {h + 1}", v and ir(de=f"{h:02d}:00", a=f"{h + 1:02d}:00" if h < 23 else ""), v) for h, v in por_hora if dias > 1 or h <= ahora.hour])}</section>"""
    lista = [camara] if camara else [*camaras, *sorted({*d["camaras"], *d["falsas"]} - {*camaras})]  # las que ya se sacaron también suman
    if total and not camara:
        mayor = max(d["camaras"].values())
        cuerpo += f"""<section class="tarjeta"><h2>Detecciones por cámara</h2><div class="barras" aria-hidden="true">{"".join(f'<div class="tira"><span>{html.escape(camaras.get(n, n))}</span><svg><rect width="{v / mayor:.2%}" height="100%"/></svg><b>{v}</b></div>' for n in lista for v in [d["camaras"].get(n, 0)])}</div>
{datos("Por cámara, en una tabla", f"Detecciones por cámara, {cuando}", ("Cámara", "Detecciones"), [(camaras.get(n, n), ir(camara=n) if n in camaras and d["camaras"].get(n) else "", d["camaras"].get(n, 0)) for n in lista])}</section>"""

    def movido(n):
        grabado, con = d["movimiento"].get(n, (0, 0))
        return "no se puede saber" if not d["dias_movimiento"] else "sin grabación" if not grabado else "menos de 1 %" if 0 < con / grabado < .01 else f"{con / grabado * 100:.0f} %"
    lugares = sorted(d["lugares"].items(), key=lambda x: -sum(x[1].values()))
    por_lugar = tabla(f"Personas por lugar, {cuando}{donde}", ("Lugar", "Personas"), [(n, ir(zona=n, que="person"), sum(v.values())) for n, v in lugares])
    if lugares and len(por_dia) > 1:
        por_lugar += datos("Por lugar y por día", f"Personas por lugar y por día{donde}", ("Día", *(n for n, _ in lugares)), [(corto(x), "", *(v.get(f"{x:%Y-%m-%d}", 0) for _, v in lugares)) for x, _ in por_dia])
    cuerpo += f"""<section class="tarjeta"><h2>Personas por lugar del piso</h2>{por_lugar if lugares else f'<p class="vacio">No se vio a nadie en un lugar pintado {cuando}.</p>'}
<p class="ayuda">Cuenta cada vez que se vio a alguien pisar ahí. La misma persona suma de nuevo si vuelve, y quien pasó por dos lugares suma en los dos. Los lugares se pintan en Ajustes, Lugares del piso.</p></section>"""
    rato = "hoy" if dias == 1 or not d["dias_movimiento"] else "último día" if d["dias_movimiento"] == 1 else f"últimos {d['dias_movimiento']} días"
    cuerpo += f"""<section class="tarjeta"><h2>Cómo anda el sistema</h2><p class="ayuda">Mucho movimiento con pocas detecciones, o muchas descartadas, puede ser una rama, una sombra o un bicho en la lente.{f" El movimiento se cuenta solo en ese rato, {rato}, porque lo que se grabó antes sin movimiento ya se borró." if d["dias_movimiento"] < dias else ""}</p>
{tabla("Movimiento y detecciones descartadas por cámara", ("Cámara", f"Tiempo con movimiento, {rato}", f"Falsas, {cuando.removeprefix('en los ')}"), [(camaras.get(n, n), ir(camara=n, descartadas="on") if d["falsas"].get(n) and n in camaras else "", movido(n), d["falsas"].get(n, 0)) for n in lista])}</section>"""
    return marco("Estadísticas", formulario + cuerpo, "/historial", volver=("/historial", "Historial"))


def encontrar(q):
    """Las detecciones que más se parecen a lo escrito."""
    texto, camaras = " ".join(q.get("texto", "").split())[:100], titulos()
    camara, resultado = q.get("camara") if q.get("camara") in camaras else "", ""
    if texto:
        try:
            puntos = dict(buscar.preguntar("buscar", texto=texto))
        except OSError:
            return cartel("Buscar", "El buscador se está iniciando. Probá de nuevo en un minuto.", '<a class="boton segundo" href="/historial">Volver al historial</a>')
        hay = {e["id"]: e for e in motor("events?" + urlencode({"ids": ",".join(puntos), "descartadas": 0, "limit": 100, **({"cameras": camara} if camara else {})}))}
        tipo = next((k for k, v in QUE.items() if texto.lower() in (v.lower(), v.lower() + "s", v.lower().replace("ón", "ones"))), None)  # «persona» sola: eso ya lo sabe el detector
        lista = "".join(f'<li><a href="/historial/ver?{urlencode({"id": e["id"]})}"><img src="/api/events/{e["id"]}/thumbnail.jpg" alt="" loading="lazy" width="72" height="72">'
                        f'<span>{dia_en_palabras(datetime.fromtimestamp(e["start_time"]))}. {html.escape(contar(e, camaras))}</span></a></li>' for e in [hay[i] for i, p in puntos.items() if i in hay and (p >= buscar.MUESTRA or hay[i]["label"] == tipo)][:20])
        resultado = f"""<section class="tarjeta"><h2>Lo más parecido a «{html.escape(texto)}»</h2>{f'<p class="ayuda">Van de más a menos parecido. Puede haber alguna equivocada.</p><ul class="hechos">{lista}</ul>' if lista else '<p class="vacio" role="status">No encontré nada parecido. Busca solo en las fotos de lo que detectaron las cámaras, no en toda la grabación.</p>'}
{f'<p><a class="boton segundo" href="/avisos/buscados?{html.escape(urlencode({"texto": texto}))}">Avisarme cuando aparezca esto</a></p>' if manda() else ""}</section>"""
    return marco("Buscar", f"""{buscador(texto, opciones([("", "Todas"), *camaras.items()], camara))}{resultado}<p><a class="boton segundo" href="/historial">Volver al historial</a></p>""", "/historial", volver=("/historial", "Historial"))


def buscador(texto="", camaras=""):
    elegir = f'<p><label for="camara">Cámara</label><select id="camara" name="camara">{camaras}</select></p>' if camaras else ""
    return f"""<form class="renglon" role="search" action="/buscar"><p><label for="texto">Buscar escribiendo, por ejemplo: persona con remera roja</label><input type="search" id="texto" name="texto" maxlength="100" required value="{html.escape(texto)}"></p>{elegir}<button>Buscar</button></form>"""


def tramo(e):
    """El rato de video de una detección, con unos segundos de más. Si duró muchísimo, el principio."""
    desde = round(e["start_time"] - 5)
    return {"camara": e["camera"], "desde": desde, "hasta": min(round((e["end_time"] or time.time()) + 5), desde + 1800)}


HECHO = {"confirmar": "Confirmado. Ese aviso no se repite más, y si entra alguien de nuevo avisa enseguida.", "guardar": "Guardada. No se borra sola, pase el tiempo que pase.", "soltar": "Ya no está guardada. Se borra cuando cumpla su plazo.",
         "falsa": "Anotado: era una falsa alarma. Si se repite algo muy parecido en esta cámara, los dos modelos van a pedir más seguridad.", "falsa-sonido": "Anotado: era una falsa alarma. Con tres en esta cámara, ese sonido va a necesitar más seguridad para avisar. En el Historial queda igual.",
         "falsa-grave": "Anotado: era una falsa alarma. Los avisos de este sonido no cambian: con algo así es mejor que sobre un aviso.", "real": "Anotado: era de verdad.", "otra": "Anotado: se había confundido.", "nombre": "Anotado. Con tres ejemplos en esta cámara, las muy parecidas van a salir con ese nombre.", "sin-nombre": "Le saqué el nombre.", "borrar": "Borrado: ya no aprende de esta."}


def en_palabras(que):
    return oido.SONIDOS[que][1] if que in oido.SONIDOS else UNO.get(que, que)


def respuesta(m):
    """Lo que contestó una persona, en palabras."""
    return (f"era {en_palabras(m['es'])}" + f", {m['nombre']}" * bool(m["nombre"])) if m["es"] else "era una falsa alarma"


def quien(e, id=""):
    """Para ponerle nombre a una persona desde su detección: con eso alcanza para que quede como conocida."""
    sabidas = "".join(f'<option value="{html.escape(n.replace("_", " "))}">' for n in motor("faces") if n != "train")
    ya = html.escape((e["sub_label"] or "").replace("_", " "))
    return f"""<h3>¿Quién es?</h3><p class="ayuda">Si se le ve la cara, queda como persona conocida, y las otras detecciones con la misma cara reciben el nombre solas.</p><form method="post" class="renglon">{id}<p><label for="persona">Nombre</label><input type="text" id="persona" name="nombre" value="{ya}" maxlength="40" autocomplete="off" list="conocidas"{"" if ya else " required"}></p><datalist id="conocidas">{sabidas}</datalist><button class="segundo" name="accion" value="nombre">{"Cambiar el nombre" if ya else "Ponerle nombre"}</button></form>"""


def dicho(h):
    """El mensaje de lo que se acaba de hacer. Al nombrar a alguien viene quien-caras-otras."""
    if not (m := re.fullmatch(r"quien-(\d{1,4})-(\d{1,4})", h or "", re.ASCII)):
        return HECHO.get(h, "")
    caras, otras = map(int, m.groups())
    if not caras:
        return "Le puse el nombre a esta detección. No se le ve bien la cara, así que con esta no alcanza para reconocer a esa persona en otras."
    return "Le puse el nombre, y desde ahora la reconoce. " + ("No encontré otras detecciones con la misma cara." if not otras else "También se lo puse a otra detección con la misma cara." if otras == 1 else f"También se lo puse a otras {otras} detecciones con la misma cara.")


def opinar(e, id=""):
    """Los botones para contestar si acertó. id: campo escondido, cuando la página no es la de esa detección."""
    m, que = aprender.marca(e["id"]), e["label"]
    boton = lambda accion, texto: f'<button class="segundo" name="accion" value="{accion}">{texto}</button>'
    es_quien = quien(e, id) if que == "person" and not e["descartada"] else ""
    if m:
        return es_quien + f'<p>Ya contestaste: {html.escape(respuesta(m))}.</p><form method="post" class="botones">{id}{boton("borrar", "Borrar lo que contesté")}</form>'
    si, no = (boton("real", f"Descartó mal: era {en_palabras(que)}"), boton("falsa", "Estuvo bien descartarla")) if e["descartada"] else (boton("real", f"Estuvo bien: era {en_palabras(que)}"), boton("falsa", "Fue una falsa alarma"))
    r = f'<form method="post" class="botones">{id}{si}{no}</form>'
    if que in oido.SONIDOS:
        return r
    r += f"""<form method="post" class="renglon">{id}<p><label for="es">Si se confundió, qué era en realidad</label><select id="es" name="es">{opciones([("", "Elegí"), *((k, v[0].upper() + v[1:]) for k, v in UNO.items() if k != que)], "")}</select></p>{boton("otra", "Era otra cosa")}</form>"""
    if que == "person":
        return r + es_quien
    sabidos = "".join(f'<option value="{html.escape(n)}">' for n, in aprender.hacer("SELECT DISTINCT nombre FROM marcas WHERE nombre != '' ORDER BY 1"))
    return r + f"""<form method="post" class="renglon">{id}<p><label for="nombre">Esto es… (un nombre, por ejemplo: Toby, o mi auto)</label><input type="text" id="nombre" name="nombre" maxlength="40" autocomplete="off" list="sabidos"></p><datalist id="sabidos">{sabidos}</datalist>{boton("nombre", "Ponerle ese nombre")}</form>"""


def deshacer(m):
    """Borra lo que contestó una persona y deja la detección como estaba."""
    mandar = lambda a, d: motor(f"events/{quote(m['id'], safe='')}/{a}", "POST", json.dumps(d).encode())
    mandar("description", {"description": m["nota"], "descartada": bool(m["descartada"]), **({"que": m["que"]} if m["es"] not in ("", m["que"]) else {})})
    if m["nombre"]:
        mandar("nombre", {"nombre": ""})
    aprender.hacer("DELETE FROM marcas WHERE id = ?", m["id"])


def calificar(e, accion, uno):
    """Anota la respuesta de una persona sobre una detección. Devuelve qué mensaje mostrar."""
    i, que, sonido, nombre = e["id"], e["label"], e["label"] in oido.SONIDOS, ""
    mandar = lambda a, d: motor(f"events/{quote(i, safe='')}/{a}", "POST", json.dumps(d).encode())
    if accion == "nombre" and que == "person":
        nombre = "_".join(uno("nombre").split())
        if nombre and (not re.fullmatch(r"[^\W_][\w-]{0,39}", nombre) or nombre.lower() == "train") or not nombre and not e["sub_label"]:
            raise Falta("El nombre solo puede tener letras, números y espacios.")
        r = mandar("quien", {"nombre": nombre})
        if nombre and not aprender.marca(i):
            calificar(e, "real", uno)
        return f"quien-{r['caras']}-{r['otras']}" if nombre else "sin-nombre"
    if accion == "borrar":
        if m := aprender.marca(i):
            deshacer(m)
        return accion
    es = {"real": que, "falsa": "", "otra": uno("es"), "nombre": que}[accion]
    if accion == "otra" and (es not in UNO or es == que or sonido):
        raise Falta("Falta elegir qué era en realidad.")
    if accion == "nombre":
        if sonido:
            raise Falta("A un sonido no se le puede poner nombre.")
        if not (nombre := aprender.nombre_limpio(uno("nombre"))):
            raise Falta("Falta escribir el nombre.")
    foto = None
    if not sonido:  # de un sonido no hay nada que mirar
        with urlopen(f"{MOTOR}/api/events/{quote(i, safe='')}/thumbnail.jpg", timeout=20) as r:
            foto = r.read()
    aprender.marcar(e, es, nombre, foto)
    opinion.olvidar(e["camera"], que, i)
    mandar("description", {"description": opinion.MARCADA + (" como falsa alarma." if not es else f": es {nombre}." if nombre else f": en realidad era {en_palabras(es)}." if accion == "otra" else ": era de verdad."), "descartada": not es, **({"que": es} if accion == "otra" else {})})
    if nombre:
        mandar("nombre", {"nombre": nombre})
    return accion if accion != "falsa" or not sonido else "falsa-sonido" if que in aprender.SONIDOS else "falsa-grave"


def lugar(caja):
    """Con palabras, en qué parte de la foto está el recuadro."""
    x0, y0, x1, y1 = caja
    x, y, parte = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) * (y1 - y0)
    alto, lado = "arriba" if y < 1 / 3 else "abajo" if y > 2 / 3 else "", "a la izquierda" if x < 1 / 3 else "a la derecha" if x > 2 / 3 else ""
    return f"{' '.join(filter(None, (alto, lado))) or 'en el centro'}, {'ocupa casi toda' if parte > .6 else 'es una parte grande de' if parte > .2 else 'es una parte mediana de' if parte > .03 else 'es muy chico en'} la imagen"


def ver(q):
    hay = motor("events?" + urlencode({"id": q.get("id", "-")}))
    if not hay:
        return cartel("Historial", "Esa detección ya no está: se borran solas con el tiempo.")
    e, camaras = hay[0], titulos()
    if not e["revisado"] and manda():  # el «visto» es de todos
        motor("vistos", "POST", json.dumps({"id": e["id"]}).encode())
    v = filtros(dict(parse_qsl(q.get("v", ""))))  # la lista de donde vino; se arma de nuevo: no se usa lo que llegó
    siguiente = next((x for x in motor("events?" + urlencode({"limit": 2, "sinver": 1, "descartadas": 0, "labels": ",".join(oido.ALERTAS), "before": e["start_time"]})) if x["id"] != e["id"]), None) if manda() else None
    siguiente = f'<a class="boton segundo" href="/historial/ver?{html.escape(urlencode({"id": siguiente["id"], **({"v": v} if v else {})}))}">Siguiente sin ver</a>' if siguiente else ""
    rato = urlencode(tramo(e))
    c = motor(f"conserva/{e['camera']}?" + urlencode({k: v for k, v in tramo(e).items() if k != "camara"}))
    porque = [razon(e), "No quedó registrado si una segunda mirada lo confirmó." if e["label"] == "person" and e["data"]["description"] is None else "", f"Pasó por: {', después '.join(e['zonas'])}." if e.get("zonas") else "", aviso(e),
              "" if e["guardado"] else f"Esta entrada del historial se conserva {c['dias']} día{'s' * (c['dias'] != 1)}{', hasta el ' + fecha(e['end_time'] + 86400 * c['dias']) if e['end_time'] else ' desde que termine'}.", conserva(c)]
    porque = "".join(f"<p>{html.escape(p)}</p>" for p in porque if p)
    d = datetime.fromtimestamp(e["start_time"])
    entera = urlencode({"camara": e["camera"], "dia": f"{d:%Y-%m-%d}", "hora": f"{d:%H:%M}"})
    boton = lambda accion, texto: f'<button class="segundo" name="accion" value="{accion}">{texto}</button>'
    caso = next((g["caso"] for g in motor("guardados") if g["evento"] == e["id"]), None) if e["guardado"] and manda() else None
    confirmar = '<section class="tarjeta"><h2>Falta confirmar este aviso</h2><p>Se repite hasta que alguien toque el botón.</p><form method="post"><button name="accion" value="confirmar">Confirmar que lo vi</button></form></section>' if manda() and aprender.hacer("SELECT 1 FROM sin_confirmar WHERE id = ?", e["id"]) else ""
    botones = f"""<form method="post" class="botones">{boton("soltar", "Ya no guardar para siempre") if e["guardado"] else boton("guardar", "Guardar para siempre")}</form><section class="tarjeta"><h2>¿Acertó?</h2>{opinar(e)}</section>""" if manda() else ""
    foto = f'<img class="video" src="/api/events/{e["id"]}/snapshot.jpg?{e.get("foto") or ""}" alt="Foto del momento de la detección" width="1280" height="720">'
    que = ", ".join(filter(None, (QUE.get(e["label"], e["label"]), seguridad(e))))
    if e.get("caja"):
        x0, y0, x1, y1 = (v * 100 for v in e["caja"])
        cuando = f"Es la imagen exacta de las {datetime.fromtimestamp(e['foto']):%H:%M:%S}, cuando mejor se vio. " if e.get("foto") else ""
        foto = f'<p>{cuando}El recuadro marca lo que la IA tomó como {html.escape(QUE.get(e["label"], e["label"]).lower())}: {lugar(e["caja"])}.</p><div class="cuadro">{foto}<div class="recuadro{" bajo" if y0 < 12 else ""}{" derecha" if x0 > 65 else ""}" aria-hidden="true" style="left:{x0:.2f}%;top:{y0:.2f}%;width:{x1 - x0:.2f}%;height:{y1 - y0:.2f}%"><span>{html.escape(que)}</span></div></div>'
    return marco("Detección", f"""<p role="status" class="mensaje">{dicho(q.get("hecho"))}</p><p class="ve">{html.escape(contar(e, camaras))}</p><p class="ayuda">{dia_en_palabras(d)}.</p>{confirmar}
<section class="tarjeta"><h2>{"Qué se detectó" if e.get("caja") else "Foto"}</h2>{foto}</section>
<video class="video" id="video" controls playsinline preload="auto" aria-label="Video de la detección" src="/clip?{html.escape(rato)}"></video><p role="status" id="aviso"></p>
<p class="botones"><button type="button" id="reproducir">Reproducir con sonido</button><a class="boton" href="/clip?{html.escape(rato)}&amp;bajar=1" download>Descargar el video</a><a class="boton segundo" href="/grabaciones?{html.escape(entera)}">Ver qué pasó antes y después</a>{siguiente}</p>
{botones}
<section class="tarjeta"><h2>Por qué se guardó</h2>{porque}</section>
{f'<section class="tarjeta"><h2>Agregar a un caso</h2>{agregar_a_caso(caso)}</section>' if manda() else ""}<script src="/avisos/video.js"></script>""", "/historial", volver=("/historial" + "?" * bool(v) + v, "Historial"))


def grabaciones(q):
    camaras = titulos()
    camara = q.get("camara") if q.get("camara") in camaras else next(iter(camaras), "")
    dia = un_dia(q.get("dia", "")) or datetime.combine(datetime.now(), datetime.min.time())
    rangos = motor(f"tramos/{camara}?" + urlencode({"desde": dia.timestamp(), "hasta": (dia + timedelta(days=1)).timestamp()})) if camara else []
    hora = lambda t: f"{datetime.fromtimestamp(t):%H:%M}"
    ir = lambda t: html.escape("/grabaciones?" + urlencode({"camara": camara, "dia": f"{datetime.fromtimestamp(t):%Y-%m-%d}", "hora": hora(t)}))
    horas = []
    for h in range(24):
        a = dia.replace(hour=h).timestamp()
        tramo = next((max(a, x) for x, y in rangos if x < a + 3600 and y > a), None)
        horas.append(f'<li><a href="{ir(tramo + 59 if tramo > a else a)}"><span class="oculto">Desde las </span>{h:02d}</a></li>' if tramo else f'<li aria-hidden="true"><span>{h:02d}</span></li>')
    hay = f'<ul class="horas-dia">{"".join(horas)}</ul>' if rangos else '<p class="vacio">Ese día no hay nada grabado de esta cámara.</p>'
    video = ""
    try:
        h = datetime.strptime(q["hora"], "%H:%M")
        desde = dia.replace(hour=h.hour, minute=h.minute).timestamp()
    except (KeyError, ValueError):
        desde = None
    horas_rapido = next((n for n in RAPIDO if str(n) == q.get("rapido")), 0)
    elegir = f'<p><label for="rapido">Velocidad</label><select id="rapido" name="rapido">{opciones([("", "Normal, 5 minutos"), *((n, "Acelerado: " + t) for n, t in RAPIDO.items())], horas_rapido)}</select></p>'
    if desde and camara:
        porque = f'<p>{html.escape(conserva(motor(f"conserva/{camara}?" + urlencode({"desde": desde, "hasta": desde + (horas_rapido * 3600 or RATO)}))))}</p>'
    if desde and horas_rapido:
        hasta = min(desde + horas_rapido * 3600, time.time())
        rato = html.escape(urlencode({"camara": camara, "desde": round(desde), "hasta": round(hasta), "rapido": 1}))
        video = f"""<section><h2>{html.escape(camaras[camara])}, acelerado. {dia_en_palabras(dia)}, de {hora(desde)} a {hora(hasta)}</h2>{porque}
<p class="ayuda">Prepararlo tarda hasta un minuto. Muestra una imagen cada {30 if horas_rapido == 12 else 10} segundos, así que algo muy rápido puede no aparecer: para eso está el Historial.</p>
<video class="video" id="video" controls playsinline preload="auto" aria-label="Grabación acelerada" src="/clip?{rato}"></video><p role="status" id="aviso"></p>
<p class="botones"><button type="button" id="reproducir">Reproducir con sonido</button><a class="boton segundo" href="/clip?{rato}&amp;bajar=1" download>Descargar</a></p></section><script src="/avisos/video.js"></script>"""
    elif desde:
        guardar = f"""<form method="post" class="renglon"><input type="hidden" name="camara" value="{html.escape(camara)}"><input type="hidden" name="desde" value="{round(desde)}"><p><label for="nombre">Nombre (si querés)</label><input type="text" id="nombre" name="nombre" maxlength="60" autocomplete="off"></p>{campos_caso("Agregar a un caso (si querés)", "Ninguno")}
<button class="segundo" name="accion" value="guardar">Guardar estos 5 minutos para siempre</button></form>""" if manda() else ""
        rato = html.escape(urlencode({"camara": camara, "desde": round(desde), "hasta": round(desde + RATO)}))
        video = f"""<section><h2>{html.escape(camaras[camara])}. {dia_en_palabras(dia)}, de {hora(desde)} a {hora(desde + RATO)}</h2>{porque}
<video class="video" id="video" controls playsinline preload="auto" aria-label="Grabación" src="/clip?{rato}"></video><p role="status" id="aviso"></p>
<p class="botones"><button type="button" id="reproducir">Reproducir con sonido</button><a class="boton segundo" href="{ir(desde - RATO)}">5 minutos antes</a><a class="boton segundo" href="{ir(desde + RATO)}">5 minutos después</a><a class="boton segundo" href="/clip?{rato}&amp;bajar=1" download>Descargar</a></p>
{guardar}</section><script src="/avisos/video.js"></script>"""
    return marco("Grabaciones", f"""<form class="renglon"><p><label for="camara">Cámara</label><select id="camara" name="camara">{opciones(camaras.items(), camara)}</select></p>
<p><label for="dia">Día</label><input type="date" id="dia" name="dia" value="{dia:%Y-%m-%d}" required></p>
<p><label for="hora">Hora</label><input type="time" id="hora" name="hora" value="{html.escape(hora(desde) if desde else f"{datetime.now() - timedelta(minutes=10):%H:%M}")}" required></p>{elegir}<button>Ver</button></form><p><a href="/movimiento">Buscar movimiento en una parte de la imagen</a></p>
{video}<section class="tarjeta"><h2>Horas grabadas, {dia_en_palabras(dia).lower()}</h2>{hay}</section>""", "/grabaciones")


LADOS = ("izquierda", "derecha", "arriba", "abajo")


def un_area(q):
    """El área que llega de la página, de 0 a 1, o None si falta o está mal."""
    try:
        x0, x1, y0, y1 = (float(q[k]) / 100 for k in LADOS)
    except (KeyError, ValueError):
        return None
    return [x0, x1, y0, y1] if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 else None


def las_partes(fijas):
    """Las partes con palabras, y lo pintado del piso en las cámaras que no giran: {clave: (texto, izquierda, derecha, arriba, abajo)}."""
    p = pisos.leer()
    return {**PARTES, **{f"{n}:{lugar['id']}": (f"Alrededor de {lugar['nombre']}, de {titulo}", *lados) for n, titulo in fijas.items() for lugar, *lados in pisos.cajas(p, n)}}


def movimiento(q):
    """En qué momentos se movió algo en una parte de la imagen."""
    todas = motor("estado")["camaras"]
    fijas = {n: c["titulo"] for n, c in todas.items() if not c["mueve"]}  # en las que giran, un lugar de la imagen no es siempre el mismo lugar
    if not fijas:
        return cartel("Buscar movimiento", "Hace falta una cámara que no gire.")
    camara = q.get("camara") if q.get("camara") in fijas else next(iter(fijas))
    partes = las_partes(fijas)
    area = un_area(q)
    parte = "area" if q.get("parte") == "area" and area else q.get("parte") if q.get("parte") in partes else "todo"
    if ":" in parte:
        camara = parte.split(":")[0]
    nombre, *lados = ("El área marcada", *area) if parte == "area" else partes[parte]
    dia = un_dia(q.get("dia", "")) or datetime.combine(datetime.now(), datetime.min.time())
    de, a = una_hora(q.get("de", "")) or "00:00", una_hora(q.get("a", ""))
    resultado = ""
    if q.get("parte") == "area" and not area:
        resultado = '<p role="status" class="mensaje mal">Falta marcar el área: dibujala sobre la imagen o completá los cuatro números.</p>'
    elif "parte" in q:
        en = lambda t: (dia + timedelta(hours=int(t[:2]), minutes=int(t[3:]))).timestamp()
        desde, hasta = en(de), en(a) if a else (dia + timedelta(days=1)).timestamp()
        hasta += 86400 * (hasta <= desde)  # cruza la medianoche
        donde = dict(zip(LADOS, lados))
        r = motor(f"movimiento/{camara}?" + urlencode({"desde": desde, "hasta": hasta, "todo": int("todo" in q), **donde}))

        def linea(x, y):
            d = datetime.fromtimestamp(x)
            ir = urlencode({"camara": camara, "dia": f"{d:%Y-%m-%d}", "hora": f"{d:%H:%M}"})
            rato = urlencode({"camara": camara, "desde": round(x - 5), "hasta": round(min(y + 5, x + 1795))})
            return f"""<li data-cambio="{html.escape(urlencode({"desde": x, "hasta": y, **donde}))}"><h3>{d:%H:%M:%S}, durante {dura(y - x)}</h3><p class="cambio" role="status"></p><p class="botones"><a class="boton segundo" href="/clip?{html.escape(rato)}">Ver el video<span class="oculto"> de las {d:%H:%M:%S}</span></a><a class="boton segundo" href="/grabaciones?{html.escape(ir)}">Ver qué pasó alrededor<span class="oculto"> de las {d:%H:%M:%S}</span></a></p></li>"""
        ratos = r["ratos"][-100:][::-1]
        texto = f"{len(ratos)} momento{'s' * (len(ratos) != 1)} con movimiento, primero {'el' if len(ratos) == 1 else 'los'} más reciente{'s' * (len(ratos) != 1)}." if ratos else "No se movió nada ahí en ese rato." if r["mirado"] else "De ese rato no hay datos: el lugar del movimiento se anota desde el 29/12/2026."
        resultado = f"""<section class="tarjeta"><h2>{html.escape(fijas[camara])}, {html.escape(nombre[0].lower() + nombre[1:])}</h2><p role="status">{texto}</p>
{'<p class="ayuda">En cada uno se compara cómo estaba ese lugar antes y después, para saber si pusieron, sacaron o corrieron algo.</p><p class="botones"><button type="button" class="segundo" id="solo" aria-pressed="false">Mostrar solo donde algo quedó distinto</button></p><p role="status" id="avance"></p>' if ratos else ""}<ul class="lista" id="ratos" data-camara="{camara}">{"".join(linea(x, y) for x, y in ratos)}</ul></section>"""
    numero = lambda k, v, t: f'<p><label for="{k}">{t}</label><input type="number" id="{k}" name="{k}" min="0" max="100" value="{v}"></p>'
    valores = [round(v * 100) for v in area] if area else [""] * 4
    return marco("Buscar movimiento", f"""<p class="ayuda">Muestra cuándo se movió algo en una parte de la imagen, aunque no haya sido una persona. Sirve para saber si alguien tocó algo de una mesa o se llevó algo.</p>
{resultado}<form class="tarjeta" id="buscar"><h2>Dónde y cuándo</h2><div class="renglon"><p><label for="camara">Cámara</label><select id="camara" name="camara">{opciones(fijas.items(), camara)}</select></p>
<p><label for="parte">Parte de la imagen</label><select id="parte" name="parte">{opciones([("area", "Un área que dibujo o escribo"), *((k, v[0]) for k, v in partes.items())], parte if "parte" in q else "area")}</select></p></div>
<fieldset id="marcar"><legend>Área</legend><p class="ayuda">Arrastrá sobre la imagen de una esquina a la otra. También se puede escribir con números de 0 a 100: a lo ancho, de izquierda a derecha; en altura, de arriba hacia abajo.</p>
<div class="lienzo dibujando" id="lienzo"><img id="imagen" alt="Imagen de la cámara, para marcar el área" width="1280" height="720"></div><p role="status" id="marcada"></p>
<div class="renglon">{"".join(numero(k, v, t) for k, v, t in zip(LADOS, valores, ("Izquierda", "Derecha", "Arriba", "Abajo")))}</div></fieldset>
<div class="renglon"><p><label for="dia">Día</label><input type="date" id="dia" name="dia" value="{dia:%Y-%m-%d}" required></p>
<p><label for="de">Desde</label><input type="time" id="de" name="de" value="{de}"></p><p><label for="a">Hasta (vacío: fin del día)</label><input type="time" id="a" name="a" value="{a}"></p></div>
<div class="fila">{llave("todo", "todo", "Incluir también lo que se mueve siempre, como ramas o alguien trabajando en ese lugar", "todo" in q)}</div><button>Buscar</button></form><script type="module" src="/avisos/movimiento.js"></script>""", "/grabaciones", volver=("/grabaciones", "Grabaciones"))


class Falta(ValueError):
    """Algo que faltó completar: el texto se le muestra a la persona."""


def numero(texto):
    if not (texto.isascii() and texto.isdigit() and len(texto) < 16):
        raise ValueError("eso no es un número")
    return int(texto)


def un_caso(q, **mas):
    """El caso que pide la dirección, con lo que tiene adentro, o None."""
    try:
        return motor(f"casos/{numero(q.get('id', ''))}?" + urlencode(mas), espera=60)
    except ValueError:
        return None
    except HTTPError as x:
        if x.code != 404:
            raise
        return None


def campos_caso(texto="Caso", ninguno="Elegí uno", actual=None):
    todos = [(c["id"], c["nombre"]) for c in motor("casos") if c["id"] != actual]
    elegir = f'<p><label for="caso">{texto}</label><select id="caso" name="caso">{opciones([("", ninguno), *todos], "")}</select></p>' if todos else ""
    return f'{elegir}<p><label for="caso_nuevo">{"O escribí el nombre de un caso nuevo" if todos else "Nombre de un caso nuevo, para agregarlo ahí"}</label><input type="text" id="caso_nuevo" name="caso_nuevo" maxlength="60" autocomplete="off"></p>'


def agregar_a_caso(actual=None, campos=""):
    esta = next((c for c in motor("casos") if c["id"] == actual), None) if actual else None
    esta = f'<p>Está en el caso <a href="/casos/ver?id={actual}">{html.escape(esta["nombre"])}</a>. Si elegís otro, se muda.</p>' if esta else ""
    return f"""{esta}<p class="ayuda">Un caso junta los videos y las fotos de un mismo hecho. Lo que agregás queda guardado para siempre.</p>
<form method="post" class="renglon">{campos}{campos_caso(actual=actual)}<button class="segundo" name="accion" value="caso">Agregar al caso</button></form>"""


def al_caso(uno, guardar):
    """Agrega al caso elegido, o a uno nuevo si le escribieron un nombre, lo que devuelva guardar. Devuelve a dónde ir."""
    mandar = lambda a, d: motor(a, "POST", json.dumps(d).encode())
    nuevo = uno("caso_nuevo").strip()
    if not nuevo and not uno("caso"):
        raise Falta("Falta elegir un caso o escribir el nombre de uno nuevo.")
    caso = None if nuevo else numero(uno("caso"))
    guardado = guardar()
    caso = mandar("casos", {"nombre": nuevo})["id"] if nuevo else caso
    mandar(f"casos/{caso}/agregar", {"guardado": guardado})
    return f"/casos/ver?id={caso}&hecho=agregar"


def cuantos_videos(n):
    return f"{n} video{'s' * (n != 1)}" if n else "Todavía sin videos"


def casos(q):
    def renglon(c):
        de, a = (f"{datetime.fromtimestamp(c[k] or 0):%d/%m/%Y}" for k in ("desde", "hasta"))
        fechas = "" if not c["cuantos"] else f", del {de}" if de == a else f", del {de} al {a}"
        return f'<li><a href="/casos/ver?id={c["id"]}"><strong>{html.escape(c["nombre"])}</strong><span>{cuantos_videos(c["cuantos"])}{fechas}</span></a></li>'
    lista = "".join(map(renglon, motor("casos")))
    crear = '<section class="tarjeta"><h2>Crear un caso</h2><form method="post" class="renglon"><p><label for="nombre">Nombre del caso</label><input type="text" id="nombre" name="nombre" maxlength="60" autocomplete="off" required></p><button name="accion" value="crear">Crear el caso</button></form></section>' if manda() else ""
    return marco("Casos", f"""<p role="status" class="mensaje">{"Caso borrado. Los videos siguen en Lo guardado para siempre." if q.get("hecho") == "borrar" else ""}</p><p class="ayuda">Un caso junta en un solo lugar los videos y las fotos de un mismo hecho, de todas las cámaras.</p>
{f'<ul class="indice">{lista}</ul>' if lista else '<p class="vacio">Todavía no hay casos.</p>'}
{crear}
<p><a class="boton segundo" href="/historial">Volver al historial</a></p>""", "/historial", volver=("/historial", "Historial"))


HECHO_CASO = {"crear": "Caso creado. Ahora agregale videos desde el Historial, Grabaciones o Lo guardado para siempre.", "agregar": "Agregado al caso. Queda guardado para siempre.", "editar": "Cambios guardados.", "sacar": "Lo saqué del caso. El video sigue en Lo guardado para siempre."}


def ver_caso(q):
    c = un_caso(q)
    if not c:
        return cartel("Casos", "Ese caso no existe o ya se borró.", '<a class="boton segundo" href="/casos">Ver los casos</a>')
    camaras = titulos()

    def renglon(g):
        d, camara = datetime.fromtimestamp(g["desde"]), html.escape(camaras.get(g["camara"], g["camara"]))
        cual, rato = f"{camara}, {d:%d/%m}, {d:%H:%M}", html.escape(urlencode({k: g[k] for k in ("camara", "desde", "hasta")}))
        sacar = f'<input type="hidden" name="guardado" value="{g["id"]}"><button class="segundo" name="accion" value="sacar">Sacar del caso<span class="oculto"> {cual}</span></button>' if manda() else ""
        foto = f'<img src="/api/events/{quote(g["evento"], safe="")}/thumbnail.jpg" alt="Foto de {cual}" loading="lazy" width="144" height="144">' if g["evento"] else ""
        return f"""<li><h3>{html.escape(g["nombre"] or "Video")}. {camara}, {dia_en_palabras(d).lower()}/{d:%Y}, {d:%H:%M}, {dura(g["hasta"] - g["desde"])}</h3>{foto}
<{"form method=post" if manda() else "div"} class="botones"><a class="boton segundo" href="/clip?{rato}">Ver el video<span class="oculto"> de {cual}</span></a><a class="boton segundo" href="/grabaciones?{html.escape(urlencode({"camara": g["camara"], "dia": f"{d:%Y-%m-%d}", "hora": f"{d:%H:%M}"}))}">Ver qué pasó alrededor<span class="oculto"> de {cual}</span></a>{sacar}</{"form" if manda() else "div"}></li>"""
    lista = "".join(map(renglon, c["guardados"]))
    bajar = f"""<p><a class="boton" href="/casos/bajar?id={c["id"]}">Descargar todo el caso</a></p><p class="ayuda">Baja un solo archivo .zip con los videos, las fotos y un resumen escrito. Puede tardar varios minutos.</p>
{'<p class="ayuda">Sacar algo del caso no borra el video: sigue en Lo guardado para siempre.</p>' if manda() else ""}""" if lista else ""
    notas = f"""<section class="tarjeta"><h2>Nombre y notas</h2><p class="ayuda">Creado el {datetime.fromtimestamp(c["creado"]):%d/%m/%Y}.</p><form method="post"><div class="fila"><label for="nombre">Nombre del caso</label><input type="text" id="nombre" name="nombre" maxlength="60" autocomplete="off" required value="{html.escape(c["nombre"])}"></div>
<div class="fila"><label for="notas">Notas, hasta 2000 letras</label><textarea id="notas" name="notas" maxlength="2000" rows="6">{html.escape(c["notas"])}</textarea></div><button name="accion" value="editar">Guardar el nombre y las notas</button></form></section>
<section class="tarjeta"><h2>Borrar el caso</h2><p>Se borran el nombre y las notas. Los videos y las fotos no se borran: quedan en Lo guardado para siempre.</p><form method="post"><div class="fila">{llave("seguro", "seguro", "Sí, quiero borrar este caso", False)}</div><button class="segundo" name="accion" value="borrar">Borrar el caso</button></form></section>""" if manda() else f'<section class="tarjeta"><h2>Notas</h2><p style="white-space:pre-line">{html.escape(c["notas"]) or "Sin notas."}</p></section>'
    return marco("Caso: " + c["nombre"], f"""<p role="status" class="mensaje">{HECHO_CASO.get(q.get("hecho"), "")}</p>
<section class="tarjeta"><h2>{cuantos_videos(len(c["guardados"]))}{", del más viejo al más nuevo" if len(c["guardados"]) > 1 else ""}</h2>{bajar}{f'<ul class="lista">{lista}</ul>' if lista else '<p class="vacio">Todavía no tiene videos.</p>' if not manda() else '<p class="vacio">Se agregan desde una detección del Historial, desde Grabaciones o desde <a href="/guardados">Lo guardado para siempre</a>.</p>'}</section>
{notas}
<p><a class="boton segundo" href="/casos">Volver a los casos</a></p>""", "/historial", volver=("/casos", "Casos"))


def guardados(q):
    camaras, todos = titulos(), motor("guardados")
    def linea(g):
        d = datetime.fromtimestamp(g["desde"])
        return f"{g['nombre'] or 'Video'}. {camaras.get(g['camara'], g['camara'])}, {dia_en_palabras(d).lower()}, {d:%H:%M}, {dura(g['hasta'] - g['desde'])}."
    uno = next((g for g in todos if str(g["id"]) == q.get("quitar")), None)
    if uno and manda():
        return marco("Dejar de guardar", f"""<p class="ve">{html.escape(linea(uno))}</p><p>{"Sale también del caso en el que está. " if uno["caso"] else ""}Vuelve a tener fecha de vencimiento, como el resto. Si ya la pasó, se borra dentro de la próxima hora y no se puede recuperar.</p>
<form method="post" class="botones"><input type="hidden" name="id" value="{uno["id"]}"><button name="accion" value="quitar">Dejar de guardarlo</button><a class="boton segundo" href="/guardados">Dejarlo guardado</a></form>""", "/historial", volver=("/historial", "Historial"))
    uno = next((g for g in todos if str(g["id"]) == q.get("caso")), None)
    if uno and manda():
        return marco("Agregar a un caso", f"""<p class="ve">{html.escape(linea(uno))}</p>{agregar_a_caso(uno["caso"], f'<input type="hidden" name="id" value="{uno["id"]}">')}<p><a class="boton segundo" href="/guardados">Volver a lo guardado</a></p>""", "/historial", volver=("/historial", "Historial"))
    nombres = {c["id"]: c["nombre"] for c in motor("casos")}
    def ir(g):
        if g["evento"]:
            return "/historial/ver?" + urlencode({"id": g["evento"]})
        d = datetime.fromtimestamp(g["desde"])
        return "/grabaciones?" + urlencode({"camara": g["camara"], "dia": f"{d:%Y-%m-%d}", "hora": f"{d:%H:%M}"})
    lista = "".join(f'<li class="fila"><a href="{html.escape(ir(g))}">{html.escape(linea(g))}</a>{f'<a href="/casos/ver?id={g["caso"]}">En el caso {html.escape(nombres[g["caso"]])}</a>' if g["caso"] in nombres else ""}{f'''<a class="boton segundo" href="/guardados?caso={g["id"]}">{"Cambiar de caso" if g["caso"] in nombres else "Agregar a un caso"}<span class="oculto">: {html.escape(linea(g))}</span></a><a class="boton segundo" href="/guardados?quitar={g["id"]}">Dejar de guardar<span class="oculto">: {html.escape(linea(g))}</span></a>''' if manda() else ""}</li>' for g in todos)
    mensaje = {"guardar": "Guardado. No se borra solo.", "quitar": "Ya no está guardado."}.get(q.get("hecho"), "")
    return marco("Guardado para siempre", f"""<p role="status" class="mensaje">{mensaje}</p><p class="ayuda">Esto no se borra aunque pasen los días o falte lugar en el disco.</p>
{f'<ul>{lista}</ul>' if todos else '<p class="vacio">Todavía no guardaste nada. Se guarda desde una detección del Historial o desde Grabaciones.</p>' if manda() else '<p class="vacio">Todavía no hay nada guardado.</p>'}<p><a class="boton segundo" href="/historial">Volver al historial</a></p>""", "/historial", volver=("/historial", "Historial"))


def pedido(ruta, q, uno):
    """Lo que se pide con los botones de estas páginas. Devuelve a dónde ir después."""
    accion = uno("accion")
    mandar = lambda a, d: motor(a, "POST", json.dumps(d).encode())
    if ruta == "/historial/ver":
        i = q.get("id", "-")
        e = motor("events?" + urlencode({"id": i}))[0]
        if accion == "confirmar":
            aprender.hacer("DELETE FROM sin_confirmar WHERE id = ?", i)
            aprender.confirmados.append(i)
        guardar = lambda: mandar("guardados", {**tramo(e), "nombre": QUE.get(e["label"], ""), "evento": i})["id"]
        if accion == "caso":
            return al_caso(uno, guardar)
        if accion == "guardar":
            guardar()
        elif accion == "soltar":
            mandar(f"guardados/{next(g['id'] for g in motor('guardados') if g['evento'] == i)}/quitar", {})
        elif accion in ("falsa", "real", "otra", "nombre", "borrar"):
            accion = calificar(e, accion, uno)
        v = filtros(dict(parse_qsl(q.get("v", ""))))
        return "/historial/ver?" + urlencode({"id": i, "hecho": accion, **({"v": v} if v else {})})
    if ruta == "/historial" and accion == "vistos":
        mandar("vistos", {"hasta": float(uno("hasta"))})
        return "/historial?hecho=vistos"
    if ruta == "/grabaciones" and accion == "guardar":
        desde = float(uno("desde"))
        guardar = lambda: mandar("guardados", {"camara": uno("camara"), "desde": desde, "hasta": desde + RATO, "nombre": uno("nombre").strip()})["id"]
        if uno("caso") or uno("caso_nuevo").strip():
            return al_caso(uno, guardar)
        guardar()
        return "/guardados?hecho=guardar"
    if ruta == "/guardados" and accion == "quitar":
        mandar(f"guardados/{int(uno('id'))}/quitar", {})
        return "/guardados?hecho=quitar"
    if ruta == "/guardados" and accion == "caso":
        return al_caso(uno, lambda: numero(uno("id")))
    if ruta in ("/casos", "/casos/ver") and accion in ("crear", "editar") and not uno("nombre").strip():
        raise Falta("Falta el nombre del caso.")
    if ruta == "/casos" and accion == "crear":
        return f"/casos/ver?id={mandar('casos', {'nombre': uno('nombre')})['id']}&hecho=crear"
    if ruta == "/casos/ver":
        i = numero(q.get("id", ""))
        if accion == "editar":
            mandar(f"casos/{i}", {"nombre": uno("nombre"), "notas": uno("notas").replace("\r\n", "\n")})
        elif accion == "sacar":
            mandar(f"casos/{i}/sacar", {"guardado": numero(uno("guardado"))})
        elif accion == "borrar":
            if not uno("seguro"):
                raise Falta("El caso no se borró. Para borrarlo, primero marcá la casilla que dice: Sí, quiero borrar este caso.")
            mandar(f"casos/{i}/borrar", {})
            return "/casos?hecho=borrar"
        else:
            raise ValueError("no existe ese pedido")
        return f"/casos/ver?id={i}&hecho={accion}"
    raise ValueError("no existe ese pedido")


def cuenta(usuario, mensaje="", mal=False, app=False):
    """app: si se está mirando desde la aplicación."""
    bajar = "" if app else '<section class="tarjeta"><h2>Aplicación para Android</h2><p class="ayuda">Trae la interfaz adentro, así gasta menos datos, y se actualiza sola. La primera vez, Android pregunta si dejás instalar desde el navegador.</p><p><a class="boton segundo" href="/app/AIcam.apk" download>Descargar la aplicación</a></p></section>'
    avisos = "" if manda() else '<section class="tarjeta"><h2>Avisos</h2><p><a class="boton segundo" href="/avisos/navegador">Avisos en este aparato</a> <a class="boton segundo" href="/avisos/presencia/telefono">Modo casa automático en este teléfono</a></p></section>'  # quien solo mira no tiene Ajustes
    return marco("Cuenta", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>
<section class="tarjeta"><h2>Sesión</h2><p>Ingresaste como {html.escape(usuario)}.</p><form method="post"><button name="accion" value="salir">Cerrar sesión</button>
<button class="segundo" name="accion" value="salir-otras">Cerrar la sesión en los demás aparatos</button></form></section>
<section class="tarjeta"><h2>Cambiar la clave</h2><p class="ayuda">Diez letras o más. Al cambiarla se cierra la sesión en los demás aparatos.</p><form method="post"><input type="text" name="usuario" value="{html.escape(usuario)}" autocomplete="username" hidden>
<div class="fila"><label for="actual">Clave actual</label><input type="password" id="actual" name="actual" autocomplete="current-password" maxlength="200" required></div>
<div class="fila"><label for="nueva">Clave nueva</label><input type="password" id="nueva" name="nueva" autocomplete="new-password" minlength="10" maxlength="200" required></div>
<button name="accion" value="clave">Cambiar la clave</button></form></section>{avisos}{bajar}""", "/cuenta")


def personas(hay, yo, quitar="", mensaje="", mal=False, nombre="", clave=None):
    """hay: {usuario: permiso}. clave: (usuario, la recién creada). Se muestra esta única vez y no queda en ningún lado."""
    if quitar in hay and quitar != yo:
        u = html.escape(quitar)
        return marco(f"Quitar a {quitar}", f"""<p>{u} no va a poder entrar más. Se cierran sus sesiones y sus aparatos dejan de recibir avisos.</p>
<form method="post" action="/personas" class="botones"><input type="hidden" name="usuario" value="{u}"><button name="accion" value="quitar">Sí, quitar a {u}</button><a class="boton segundo" href="/personas">No, volver</a></form>""", "/personas")
    def una(i, u, permiso):
        n = html.escape(u)
        if u == yo:
            return f'<li class="fila"><h3>{n}</h3><p>Sos vos. Permiso: {PERMISOS[permiso]}. Tu clave se cambia en <a href="/cuenta">Cuenta</a>.</p></li>'
        return f"""<li class="fila"><h3>{n}</h3><form method="post" action="/personas"><input type="hidden" name="usuario" value="{n}"><div class="renglon"><p><label for="permiso{i}">Permiso<span class="oculto"> de {n}</span></label><select id="permiso{i}" name="permiso">{opciones(PERMISOS.items(), permiso)}</select></p>
<button class="segundo" name="accion" value="permiso">Cambiar permiso<span class="oculto"> de {n}</span></button><button class="segundo" name="accion" value="clave">Crear una clave nueva<span class="oculto"> para {n}</span></button><a class="boton segundo" href="/personas?{urlencode({"quitar": u})}">Quitar<span class="oculto"> a {n}</span></a></div></form></li>"""
    nueva = f"""<section class="tarjeta"><h2>Clave de {html.escape(clave[0])}</h2><p class="ayuda" id="unica">Copiala ahora: no se vuelve a mostrar. Los guiones son parte de la clave. Después la puede cambiar en Cuenta.</p>
<div class="fila"><label for="recien">Clave</label><input type="text" id="recien" value="{html.escape(clave[1])}" aria-describedby="unica" autocomplete="off" spellcheck="false" readonly></div></section>""" if clave else ""
    return marco("Quiénes pueden entrar", f"""<p role="status" class="mensaje{" mal" if mal else ""}">{html.escape(mensaje)}</p>{nueva}
<section class="tarjeta"><h2>Quiénes pueden entrar</h2><p class="ayuda">«Solo mirar» ve las cámaras, el historial y las grabaciones, y recibe avisos en sus aparatos. No mueve cámaras, no guarda ni borra, y no cambia ajustes. Al cambiarle a alguien el permiso o la clave, tiene que volver a ingresar.</p>
<ul>{"".join(una(i, u, p) for i, (u, p) in enumerate(hay.items()))}</ul></section>
<section class="tarjeta"><h2>Agregar una persona</h2><form method="post" action="/personas"><div class="fila"><label for="nuevo">Nombre para ingresar</label><input type="text" id="nuevo" name="usuario" maxlength="30" required autocomplete="off" autocapitalize="none" spellcheck="false" aria-describedby="como" value="{html.escape(nombre)}"></div>
<p class="ayuda" id="como">Letras sin tilde, números, punto y guion, sin espacios. La clave la crea el sistema y te la muestra una sola vez.</p>
<div class="fila"><label for="permiso">Permiso</label><select id="permiso" name="permiso">{opciones(PERMISOS.items(), "mirar")}</select></div><button name="accion" value="agregar">Agregar</button></form></section>""", "/personas")


def telefono(q):
    """Adentro de la aplicación este enlace abre su propia pantalla: acá solo se llega con un navegador."""
    return marco("Usar este teléfono como cámara", """<section class="tarjeta"><p>Un teléfono Android puede quedar fijo, mirando un lugar, como una cámara más: graba, reconoce y avisa.</p>
<p>Se hace desde la aplicación AIcam, en el teléfono que va a ser la cámara: Ajustes, Usar este teléfono como cámara.</p><p><a class="boton" href="/cuenta">Descargar la aplicación, en Cuenta</a></p></section>""", "/telefono")


PAGINAS = {"/": camaras_en_vivo, "/telefono": telefono, "/camara": una_camara, "/historial": historial, "/historial/ver": ver, "/buscar": encontrar, "/grabaciones": grabaciones, "/guardados": guardados, "/casos": casos, "/casos/ver": ver_caso, "/movimiento": movimiento, "/ajustes": ajustes, "/estadisticas": estadisticas}


def probar():
    global motor, urlopen
    import io, tempfile
    acceso.permiso, base, carpeta = "todo", aprender.ARCHIVO, tempfile.TemporaryDirectory()
    aprender.ARCHIVO = carpeta.name + "/a.db"
    real, t = motor, datetime(2026, 12, 29, 19, 15).timestamp()
    assert [dura(x) for x in (0, 1, 13, 60, 61, 125)] == ["1 segundo", "1 segundo", "13 segundos", "1 minuto", "1 minuto y 1 segundo", "2 minutos y 5 segundos"] and [dura(x) for x in (3600, 7260, 21304)] == ["1 hora", "2 horas y 1 minuto", "5 horas y 55 minutos"]
    assert dia_en_palabras(datetime(2026, 12, 28), datetime(2026, 12, 29, 8)) == "Ayer, lunes 28/12"
    e = {"id": "1-a", "camera": "c1", "label": "person", "sub_label": "Ana_Paz", "start_time": t, "end_time": t + 13, "descartada": True, "guardado": False, "revisado": False, "data": {"top_score": .8, "description": "<b>nota"}}
    assert contar(e, {"c1": "Patio"}) == "Persona, parece Ana Paz. Patio, 19:15, duró 13 segundos."
    pedidos, mandados = [], []

    def motor(ruta, metodo="GET", datos=None, **k):
        pedidos.append(ruta)
        if metodo == "POST":
            mandados.append((ruta, json.loads(datos)))
            return {"id": 5, "caras": 2, "otras": 3}
        if ruta == "faces":
            return {"Ana_Paz": ["1.jpg"], "train": []}
        if ruta == "casos":
            return [{"id": 3, "nombre": '"><script>', "cuantos": 2, "desde": t - 86400, "hasta": t}, {"id": 4, "nombre": "Vacío", "cuantos": 0, "desde": None, "hasta": None}]
        if ruta.startswith("casos/"):
            return {"id": 3, "nombre": '"><script>', "notas": '</textarea><script>"', "creado": t, "guardados": [{**g, "caso": 3} for g in motor("guardados")]}
        if ruta == "filtros":
            return {"tipos": ["person", "truck"], "nombres": ["Ana_Paz", '"><script>'], "zonas": ["Portón", '"><script>'], "sinver": 2}
        if ruta == "guardados":
            return [{"id": 1, "camara": "c1", "desde": t, "hasta": t + 60, "nombre": '"><script>', "evento": None, "caso": 3}, {"id": 2, "camara": "c1", "desde": t, "hasta": t + 60, "nombre": "", "evento": "1-a", "caso": None}]
        if ruta.startswith("linea"):
            dia_ = datetime(2026, 12, 29).timestamp()
            return {"grabado": [900] * 80 + [0] * 16, "movido": [0] * 77 + [600, 30] + [0] * 17, "eventos": [{"id": "1-a", "que": "person", "desde": t, "hasta": t + 13}, {"id": "2-b", "que": "ladrido", "desde": t, "hasta": t + 1}, {"id": "3-c", "que": "car", "desde": dia_, "hasta": dia_ + 1}]}
        if ruta.startswith("estadisticas"):
            return cuentas
        if "ids=" in ruta:
            return [{**e, "id": "2"}, {**e, "id": "1"}]
        if ruta.startswith("conserva"):
            return rato
        if ruta.startswith("movimiento"):
            return {"mirado": 9, "ratos": [[t, t + 20]]}
        return {"camaras": {"c2": {"titulo": 'Fija "<x>', "mueve": False, "habla": True, "bien": True}, "c1": {"titulo": 'Patio "<x>', "mueve": True, "habla": False, "bien": True}}} if ruta == "estado" else [[t, t + 600]] if ruta.startswith("tramos") else [e] * 31
    luego = time.time() + 86400
    rato = {"dias": 30, "hay": True, "guardado": "", "que": ["ladrido", "person"], "motivos": [["todo", 5], ["movimiento", luego], ["personas", luego]]}
    assert razon(e) == "Se guardó porque se reconoció una persona, con 80 % de seguridad. Después se descartó. <b>nota"
    si = {**e, "descartada": False, "avisa": True, "zonas": ["<x>"], "data": {"top_score": .8, "description": "Una segunda mirada confirmó que parece una persona."}}
    assert razon(si) == "Se guardó porque se reconoció una persona, con 80 % de seguridad. Una segunda mirada confirmó que parece una persona."
    vieja = {**e, "descartada": False, "avisa": None, "zonas": [], "end_time": None, "data": {"top_score": None, "description": None}}
    assert razon(vieja) == "Se guardó porque se reconoció una persona." and "No quedó registrado si por" in aviso(vieja)
    assert razon({**vieja, "label": "grito", "guardado": True, "data": {"top_score": .62, "description": None}}) == "Se guardó porque se oyó algo parecido a un grito, con 62 % de seguridad. Está guardada para siempre."
    assert "lugares pintados" in aviso({**si, "avisa": False}) and ", correspondía avisar" in aviso(si) and ", no correspondía avisar" in aviso({**si, "avisa": False, "zonas": []}) and all("No hay registro" in aviso({**si, "label": q}) for q in ("person", "car", "grito"))
    assert "nunca avisa" in aviso({**si, "label": "truck"}) and set(UNO) | set(oido.SONIDOS) == set(QUE)
    assert conserva(rato) == f"Del video se conserva: las partes con movimiento, hasta el {fecha(luego)}; las partes con detecciones (ladridos, persona), hasta el {fecha(luego)}. Si falta lugar en el disco, puede borrarse antes."
    assert conserva({**rato, "guardado": "todo"}) == "El video está guardado para siempre." and conserva({**rato, "guardado": "parte"}).startswith("Una parte") and "ya cumplió" in conserva({**rato, "motivos": []}) and "No hay" in conserva({**rato, "hay": False})
    antes = dict(e)
    for otra, dice in ((si, "Pasó por: &lt;x&gt;."), (vieja, "30 días desde que termine"), ({**si, "end_time": t + 13}, "30 días, hasta el jueves 28/01"), ({**vieja, "caja": [.4, .1, .7, 1]}, "No quedó registrado si una segunda mirada")):
        e.clear(), e.update(otra)
        assert dice in ver({"id": "1-a"}) and "Por qué se guardó" in ver({"id": "1-a"}) and "<x>" not in ver({"id": "1-a"}), dice
    e.clear(), e.update(antes)
    assert "Del video se conserva" in grabaciones({"camara": "c1", "dia": "2026-12-28", "hora": "19:15"})
    aprender.hacer("INSERT INTO sin_confirmar VALUES('1-a', 'Persona en <x>', '', ?, ?, 1)", t, t)
    assert "Confirmar que lo vi" in ver({"id": "1-a"}) and "Persona en &lt;x&gt;, a las 19:15" in camaras_en_vivo({})
    acceso.permiso = "mirar"
    assert "Confirmar que lo vi" not in ver({"id": "1-a"}) and "sin confirmar" not in camaras_en_vivo({})
    acceso.permiso = "todo"
    assert "hecho=confirmar" in pedido("/historial/ver", {"id": "1-a"}, lambda k: "confirmar" if k == "accion" else "") and "Confirmar que lo vi" not in ver({"id": "1-a"}) and "sin confirmar" not in camaras_en_vivo({})
    hoy = datetime.combine(datetime.now(), datetime.min.time())
    nada = {"desde": (hoy - timedelta(days=6)).timestamp(), "antes_desde": (hoy - timedelta(days=13)).timestamp(), "inicio": None, "antes": None, "dias_movimiento": 3} | {k: {} for k in ("que", "dias", "horas", "camaras", "falsas", "movimiento", "lugares")}
    cuentas = nada
    h = estadisticas({})
    assert "Todavía no hay datos" in h and "<table" not in h and "<svg>" not in h
    cuentas = {**nada, "inicio": (hoy - timedelta(days=2)).timestamp() + 60, "que": {"person": 3, "dog": 1, "ladrido": 1}, "dias": {f"{hoy - timedelta(days=1):%Y-%m-%d}": 4, f"{hoy:%Y-%m-%d}": 1}, "horas": {"19": 4, "23": 1}, "camaras": {"c1": 4, '"><script>': 1}, "falsas": {"c1": 2}, "movimiento": {"c1": [1000, 250], "c2": [1000, 1]}}
    con = estadisticas({}), cuentas.update(lugares={"Patio": {f"{hoy:%Y-%m-%d}": 2}, "<x>": {f"{hoy:%Y-%m-%d}": 1, f"{hoy - timedelta(days=1):%Y-%m-%d}": 4}}), estadisticas({}), cuentas.update(lugares={})
    assert "No se vio a nadie en un lugar pintado en los últimos 7 días." in con[0] and "zona=Patio" in con[2] and "<td>1</td><td>2</td>" in con[2] and "<td>4</td><td>0</td>" in con[2] and "<x>" not in con[2]
    h = estadisticas({"camara": "nada", "dias": "9"})
    assert pedidos[-1] == "estadisticas?camara=&dias=7" and "Hubo 5 detecciones en los últimos 7 días: 3 de personas, 1 de animales, ninguna de vehículos y 1 de sonidos." in h
    assert f"El día con más actividad fue el {DIAS[(hoy.weekday() - 1) % 7]}" in h and "la de las 19, con 4 detecciones" in h and "Solo hay datos desde el" in h and "Comparado" not in h
    assert "últimos 3 días" in h and "<td>25 %</td><td>2</td>" in h and "menos de 1 %" in h and h.count("<caption>") == 5 and h.count('scope="row"') == 3 + 3 + 24 + 3 + 3
    assert f"/historial?dia={hoy - timedelta(days=1):%Y-%m-%d}" in h and "de=19%3A00&amp;a=20%3A00" in h and "<script>" not in h and "<x>" not in h
    h = estadisticas({"camara": "c1", "dias": "1"})
    assert pedidos[-1] == "estadisticas?camara=c1&dias=1" and "Detecciones por cámara" not in h and "que=person" in h and "camara=c1&amp;dia=" in h
    cuentas |= {"antes": {"person": 5}, "horas": {f"{x:02d}": 1 for x in range(5)}}
    h = estadisticas({})
    assert "Comparado con los 7 días anteriores, hasta esta misma hora: 5 detecciones contra 5, igual. De personas, 3 contra 5, 2 menos." in h and "La hora con más" not in h and "Las horas con más" not in h
    cuentas = {**nada, "inicio": nada["antes_desde"] - 60}
    h = estadisticas({"dias": "30"})
    assert "No hubo detecciones en los últimos 30 días." in h and "faltan datos" in h and "sin grabación" in h and "por día" not in h
    h = historial({"camara": "c1", "que": "person", "dia": "2026-12-29"})
    pedidos[:] = [p for p in pedidos if not p.startswith("linea")]
    assert "cameras=c1" in pedidos[-1] and "descartadas=0" in pedidos[-1] and h.count("/historial/ver") == 30 and "Ver más viejas" in h and h.count("Se guardó porque") == 30 and "<b>nota" not in h
    h = linea_de_tiempo("c1", '"><x>', datetime(2026, 12, 29))
    assert "Hubo movimiento durante 10 minutos y 30 segundos, 1 alerta y 2 puntos sin alerta (ladridos, auto). La hora con más movimiento fue la de las 19." in h and "<x>" not in h
    assert "A las 19: 10 minutos de movimiento, 1 alerta, 1 punto sin alerta: ladridos" in h and "de=19%3A00&amp;a=20%3A00" in h and h.count('class="hay"') == 240 and h.count("h.01") == 2 and "&amp;que=todo" in h and 'x="770.0"' in h
    h = historial({"quien": "Ana_Paz", "zona": "Portón", "de": "22:00", "a": "06:00", "sinver": "on"})
    pedidos[:] = [p for p in pedidos if not p.startswith("linea")]
    assert all(x in pedidos[-1] for x in ("sub_labels=Ana_Paz", "zona=Port", "de=22%3A00", "a=06%3A00", "sinver=1")) and "Ana Paz, Portón" in h and "Marcar todo" not in h
    for q, va in (({}, "&labels=person%2Cdisparo%2Cvidrio%2Cgrito%2Cvoces"), ({"que": "todo"}, ""), ({"que": "car"}, "&labels=car"), ({"quien": "Ana_Paz"}, "&sub_labels")):
        historial(q)
        fue = next(p for p in reversed(pedidos) if p.startswith("events"))
        assert va in fue and ("labels" in fue) == bool(va), (q, fue)
    assert "Marcar todo" in historial({}) and "Marcar todo" in historial({"sinver": "on"}) and "Sin ver." in h and "2 alertas sin ver" in camaras_en_vivo({})
    assert ">Camión<" in h and "Mochila" not in h and '"backpack" selected' in historial({"que": "backpack"})  # los tipos menos comunes, solo si hubo alguno
    e.update(label="truck", caja=[.4, .1, .7, 1])
    assert "tomó como camión" in ver({"id": "1-a"}) and contar(e, {}).startswith("Camión, ")
    e.update(label="person")
    e["caja"] = [.41, .1, .76, 1]
    assert lugar(e["caja"]) == "en el centro, es una parte grande de la imagen" and lugar([0, .8, .1, .95]) == "abajo a la izquierda, es muy chico en la imagen"
    e["foto"] = e["start_time"]
    h2 = ver({"id": "1-a"})
    assert "Es la imagen exacta de las " in h2 and h2.index("recuadro") < h2.index("<video") and f"snapshot.jpg?{e['foto']}" in h2
    assert "left:41.00%;top:10.00%;width:35.00%" in ver({"id": "1-a"}) and "recuadro bajo" in ver({"id": "1-a"})
    del e["caja"], e["foto"]
    assert "recuadro" not in ver({"id": "1-a"})
    antes, buscar.preguntar = buscar.preguntar, lambda *a, **k: [["1", .2], ["9", .15], ["2", .1]]
    h = encontrar({"texto": '"><script> gato'})
    assert h.index("ver?id=1") < h.index("ver?id=2") and "id=9" not in h and "><script>" not in h and "ids=1%2C9%2C2" in pedidos[-1]
    buscar.preguntar = lambda *a, **k: [["1", .077], ["2", .07]]
    assert "No encontré nada" in encontrar({"texto": "martillo"}) and encontrar({"texto": "Personas"}).count("ver?id=") == 2 and "No encontré nada" in encontrar({"texto": "camiones"})
    buscar.preguntar = antes
    assert un_area({"izquierda": "10", "derecha": "30", "arriba": "0", "abajo": "100"}) == [.1, .3, 0, 1] and all(un_area(dict(zip(LADOS, v))) is None for v in (("30", "10", "0", "9"), ("nan", "10", "0", "9"), ("0", "101", "0", "9"), ("0", "", "0", "9")))
    h = movimiento({"parte": "area", "izquierda": "10", "derecha": "30", "arriba": "40", "abajo": "60", "todo": "on"})
    assert "izquierda=0.1" in pedidos[-1] and "todo=1" in pedidos[-1] and "desde=" in h.split('data-cambio="')[1][:40] and "Falta marcar" in movimiento({"parte": "area"})
    h = movimiento({"parte": "20", "dia": "2026-12-29", "de": "22:00", "a": "06:00"})
    assert "abajo a la izquierda" in h and "19:15:00, durante 20 segundos" in h and "arriba=0.66" in pedidos[-1] and pedidos[-1].startswith("movimiento/c2") and "No hay datos" not in h
    assert float(pedidos[-1].split("hasta=")[1].split("&")[0]) - float(pedidos[-1].split("desde=")[1].split("&")[0]) == 8 * 3600
    assert 'value="casa" aria-pressed="true"' in camaras_en_vivo({}, "casa") and "aria-pressed" not in camaras_en_vivo({}, "")
    pedidos.clear()
    assert "vistos" not in pedidos and ver({"id": "1-a"}) and "vistos" in pedidos
    h = historial({"camara": next(iter(titulos())), "que": "person"})
    assert "v=camara" in h and h.index("ver?id=") < h.index("Línea de tiempo") and "Ayer</a>" in h
    h = ver({"id": "1-a", "v": "que=person&x=1&dia=\"><b>"})
    assert 'href="/historial?que=person&amp;dia=%22%3E%3Cb%3E">Volver a Historial' in h and "Reproducir con sonido" in h and "autoplay" not in h and "x=1" not in h
    assert "rapido=1" in grabaciones({"camara": "c1", "dia": "2026-12-28", "hora": "19:15", "rapido": "4"}) and "rapido=1" not in grabaciones({"camara": "c1", "dia": "2026-12-28", "hora": "19:15", "rapido": "9"})
    todo = [f(q) for f in PAGINAS.values() for q in ({"c": "c1", "id": "1-a", "camara": "c1", "dia": "2026-12-29", "hora": "19:15"}, {"c": '"><script>', "dia": '"><script>', "hora": '"><script>', "camara": '"><script>', "antes": "x"})]
    assert all("<x>" not in p and '"><script>' not in p for p in todo) and todo[2 * list(PAGINAS).index("/grabaciones")].count("Desde las") == 1, "falta escapar"
    assert 'quitar=1"' in guardados({}) and "/historial/ver?id=1-a" in guardados({}) and "no se puede recuperar" in guardados({"quitar": "1"})
    # contestar si acertó
    como = dict(e)
    e.update(label="person", descartada=False)
    abrir, urlopen, olvidar, opinion.olvidar = urlopen, lambda *a, **k: io.BytesIO(b"foto"), opinion.olvidar, lambda *a: None
    dice = lambda accion, **f: mandados.clear() or calificar(e, accion, lambda k: f.get(k, ""))
    h = ver({"id": "1-a"})
    assert "Estuvo bien: era una persona" in h and "Fue una falsa alarma" in h and 'value="person"' not in h and "¿Quién es?" in h
    assert dice("nombre", nombre=" Ana  Paz ") == "quien-2-3" and mandados[0] == ("events/1-a/quien", {"nombre": "Ana_Paz"}) and mandados[1][1]["descartada"] is False and "¿Quién es?" in ver({"id": "1-a"}) and "a otras 3 detecciones" in dicho("quien-2-3") and "No se le ve bien" in dicho("quien-0-0") and not dicho("quien-<x>-1")
    assert dice("borrar")
    assert dice("otra", es="dog") == "otra" and mandados == [("events/1-a/description", {"description": "Marcada a mano: en realidad era un perro.", "descartada": False, "que": "dog"})]
    e.update(label="dog", era="person")
    assert "se reconoció una persona" in razon(e) and "Ya contestaste: era un perro." in ver({"id": "1-a"}) and aprender.marca("1-a")["que"] == "person"
    assert dice("nombre", nombre='"><x>') == "nombre" and mandados[-1] == ("events/1-a/nombre", {"nombre": '"><x>'}) and "<x>" not in ver({"id": "1-a"}) and "era un perro, &quot;" in ver({"id": "1-a"})
    assert dice("borrar") == "borrar" and mandados == [("events/1-a/description", {"description": "<b>nota", "descartada": False, "que": "person"}), ("events/1-a/nombre", {"nombre": ""})] and not aprender.marca("1-a")
    e.update(label="person", descartada=True)
    assert "Descartó mal: era una persona" in ver({"id": "1-a"}) and "Estuvo bien descartarla" in ver({"id": "1-a"}) and dice("falsa") == "falsa" and mandados[0][1]["descartada"] and dice("borrar") and mandados[0][1] == {"description": "<b>nota", "descartada": True}
    for accion, f in (("otra", {}), ("otra", {"es": "person"}), ("otra", {"es": "<x>"}), ("nombre", {"nombre": "<x>"}), ("nombre", {"nombre": "train"})):
        try:
            dice(accion, **f)
        except Falta:
            assert not mandados and not aprender.marca("1-a")
            continue
        raise AssertionError((accion, f))
    for que, da in (("ladrido", "falsa-sonido"), ("grito", "falsa-grave")):
        e.update(label=que)
        assert dice("falsa") == da and "Era otra cosa" not in ver({"id": "1-a"}) and dice("borrar") and "que" not in mandados[0][1]
    aprender.anotar_aviso("1-a")
    assert aviso(e) == "Salió un aviso por esto."
    aprender.hacer("INSERT INTO lugares(nombre, camara, estado, ahora, seguro, desde, mirado) VALUES('<x>', 'c1', 'abierto', 'abierto', .999, 1, ?)", time.time())
    assert "&lt;x&gt;: abierto, con 99 % de seguridad" in camaras_en_vivo({})
    e.update(como), e.pop("era")
    ir = lambda ruta, q={}, **f: pedido(ruta, q, lambda k: f.get(k, ""))
    assert ir("/historial/ver", {"id": "1-a"}, accion="soltar").endswith("hecho=soltar") and pedidos[-1] == "guardados/2/quitar"
    assert ir("/grabaciones", accion="guardar", desde="100", camara="c1") == "/guardados?hecho=guardar" and tramo({**e, "end_time": t + 9e4})["hasta"] == round(t - 5) + 1800
    assert ir("/historial", accion="vistos", hasta="5") == "/historial?hecho=vistos"
    h = casos({})
    assert "2 videos, del 28/12/2026 al 29/12/2026" in h and "Todavía sin videos" in h and "<script>" not in h
    h = ver_caso({"id": "3"})
    assert "<script>" not in h and h.count("</textarea>") == 1 and h.count('value="sacar"') == 2 and h.count("thumbnail.jpg") == 1 and "Ver el video<span" in h and "29/12/2026, 19:15, 1 minuto" in h
    assert all("no existe" in ver_caso({"id": x}) for x in ("", "x", "-1", "3/borrar", "²", "9" * 30))
    assert "Cambiar de caso" in guardados({}) and "se muda" in guardados({"caso": "1"}) and "<script>" not in guardados({"caso": "1"}) and "Sale también del caso" in guardados({"quitar": "1"})
    mandados.clear()
    assert ir("/historial/ver", {"id": "1-a"}, accion="caso", caso="3") == "/casos/ver?id=3&hecho=agregar" and [r for r, _ in mandados] == ["guardados", "casos/3/agregar"] and mandados[-1][1] == {"guardado": 5}
    mandados.clear()
    assert ir("/grabaciones", accion="guardar", desde="100", camara="c1", caso="3", caso_nuevo=" Robo ") == "/casos/ver?id=5&hecho=agregar" and [r for r, _ in mandados] == ["guardados", "casos", "casos/5/agregar"]
    mandados.clear()
    assert ir("/guardados", accion="caso", id="2", caso="4") and mandados == [("casos/4/agregar", {"guardado": 2})]
    assert ir("/casos", accion="crear", nombre="Robo") == "/casos/ver?id=5&hecho=crear" and ir("/casos/ver", {"id": "3"}, accion="editar", nombre="a", notas="b\r\nc") and mandados[-1] == ("casos/3", {"nombre": "a", "notas": "b\nc"})
    assert ir("/casos/ver", {"id": "3"}, accion="sacar", guardado="2") == "/casos/ver?id=3&hecho=sacar" and ir("/casos/ver", {"id": "3"}, accion="borrar", seguro="on") == "/casos?hecho=borrar"
    mandados.clear()
    for ruta, q, f in (("/casos/ver", {"id": "3"}, {"accion": "borrar"}), ("/casos/ver", {"id": "3/x"}, {"accion": "borrar", "seguro": "on"}), ("/casos/ver", {"id": "3"}, {"accion": "sacar", "guardado": "x"}), ("/casos/ver", {"id": "3"}, {"accion": "x"}),
                       ("/casos", {}, {"accion": "crear", "nombre": " "}), ("/historial/ver", {"id": "1-a"}, {"accion": "caso"}), ("/historial/ver", {"id": "1-a"}, {"accion": "caso", "caso": "3/borrar"})):
        try:
            ir(ruta, q, **f)
        except ValueError:
            continue
        raise AssertionError((ruta, f))
    assert not mandados
    for malo in ({"accion": "x"}, {"accion": "quitar", "id": "1/../x"}):
        try:
            ir("/guardados", **malo)
        except ValueError:
            continue
        raise AssertionError(malo)
    del acceso.permiso  # sin permiso puesto, lo de menos: ningún control que cambie algo
    pedidos.clear()
    buscar.preguntar = lambda *a, **k: [["1", .2]]
    todo = [f(q) for r, f in PAGINAS.items() if r != "/ajustes" for q in ({"c": "c1", "id": "1-a", "camara": "c1", "dia": "2026-12-29", "hora": "19:15", "texto": "gato", "quitar": "1"}, {})] + [cuenta("beto")]
    assert "vistos" not in pedidos and all(x not in p for p in todo for x in ("/ajustes", 'id="mando"', 'name="modo"', "/guardados?quitar=", "/avisos/buscados", 'href="/avisos/"'))
    caso = ver_caso({"id": "3"})
    assert 'method=' not in caso and "<textarea" not in caso and "&lt;/textarea&gt;" in caso and "/casos/bajar?id=3" in caso and 'method="post"' not in guardados({"caso": "1"})
    assert not any('method="post"' in p for p in todo[:-1]) and "/avisos/navegador" in todo[-1] and all('href="/cuenta"' in p for p in todo) and "Volver a" not in todo[-1]
    buscar.preguntar = antes
    assert "Volver a Cuenta" in marco("x", "", "/avisos/navegador")
    acceso.permiso = "todo"
    h = personas({"ana": "todo", '"><x>': "mirar"}, "ana", clave=("beto", "abcd-efgh"), nombre='"><x>')
    assert "<x>" not in h and h.count("abcd-efgh") == 1 and h.count("Sos vos") == 1 and "quitar=ana" not in h and "quitar=%22" in h and '<option value="mirar" selected>' in h
    assert "Sí, quitar a beto" in personas({"ana": "todo", "beto": "mirar"}, "ana", "beto") and "Sí, quitar" not in personas({"ana": "todo"}, "ana", "ana") + personas({"ana": "todo"}, "ana", "beto")
    del acceso.permiso
    motor, urlopen, opinion.olvidar, aprender.ARCHIVO = real, abrir, olvidar, base
    carpeta.cleanup()
    assert "&lt;x" in ingreso("<x", "")
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
