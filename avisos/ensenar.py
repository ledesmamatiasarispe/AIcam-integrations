"""Páginas para enseñarle al sistema: el repaso de lo que vio, lo que ya aprendió y los estados de un lugar. Lo aprendido se guarda en aprender.py.
Uso: ensenar.py probar"""
import base64, html, json, os, sys, time
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import urlopen
import aprender, oido, opinion, paginas, ronda
from marco import acceso, cartel, llave, manda, marco, opciones
from motor import OTROS

POR_PAGINA, DIAS_REPASO, EJEMPLOS = 30, 7, 60  # respuestas por página; hasta cuándo se repasa; ejemplos de cada estado que se guardan
Falta = paginas.Falta


def duda(e, m):
    """Qué tan cerca estuvo de decidirse al revés: 0, por un pelo. m: lo que dijeron los dos modelos, si se sabe."""
    if m:
        return min(abs(m["clip"] - opinion.LIMITE) / opinion.LIMITE, 9 if m["placa"] is None else abs(m["placa"] - opinion.VISTA) / opinion.VISTA)
    return 1 + (e["data"]["top_score"] or 1)  # animales y vehículos: solo se sabe la seguridad del detector


def por_repasar(ahora):
    """[(detección, si salió un aviso, duda)]: primero las que avisaron, después las más dudosas."""
    avisadas, miradas = {i for i, in aprender.hacer("SELECT id FROM avisados")}, {m["id"]: m for m in aprender.hacer("SELECT * FROM miradas")}
    hechas = {i for i, in aprender.hacer("SELECT id FROM marcas")}
    todas = [(e, e["id"] in avisadas, duda(e, miradas.get(e["id"]))) for e in paginas.motor("events?" + urlencode({"limit": 500, "after": ahora - DIAS_REPASO * 86400}))
             if e["end_time"] and e["id"] not in hechas and not (e["data"]["description"] or "").startswith(opinion.MARCADA) and e["label"] not in OTROS and (e["label"] not in oido.SONIDOS or e["id"] in avisadas)]
    return sorted(todas, key=lambda x: (not x[1], x[2]))


def saltadas_de(q):
    try:
        return min(paginas.numero(q.get("saltadas", "0")), 500)
    except ValueError:
        return 0


def repaso(q):
    n, lista = saltadas_de(q), por_repasar(time.time())
    listo = paginas.dicho(q.get("hecho"))
    if n >= len(lista):
        return marco("Repaso", f"""<p role="status" class="mensaje">{listo}</p><p class="vacio">{"No queda nada más por repasar. Salteaste " + str(len(lista)) + "." if lista else "No hay nada para repasar."}</p>
<p class="botones">{'<a class="boton segundo" href="/repaso">Empezar de nuevo con las salteadas</a>' if lista else ""}<a class="boton segundo" href="/historial">Ir al historial</a></p>""", "/repaso")
    e, avisada, cuanta = lista[n]
    porque = "Por esta salió un aviso." if avisada else "En esta el sistema dudó." if cuanta < .4 else "En esta estaba bastante seguro."
    creyo = f"El sistema creyó {'oír' if e['label'] in oido.SONIDOS else 'ver'} {paginas.en_palabras(e['label'])}{', y después la descartó' if e['descartada'] else ''}."
    donde = f"Lo que marcó está {paginas.lugar(e['caja'])}." if e.get("caja") else ""
    ver = html.escape(urlencode({"id": e["id"]}))
    return marco("Repaso", f"""<p role="status" class="mensaje">{listo}</p><p class="ayuda">Contestá las que quieras, de a una. Si no estás seguro, salteala: una respuesta equivocada enseña mal.</p>
<section class="tarjeta"><h2>{html.escape(creyo)}</h2><p class="ve">{html.escape(paginas.contar(e, paginas.titulos()))} {paginas.dia_en_palabras(datetime.fromtimestamp(e["start_time"]))}.</p><p>{porque} {donde} {html.escape(e["data"]["description"] or "")}</p>
<img src="/api/events/{e["id"]}/thumbnail.jpg" alt="Recorte de lo que marcó" width="175" height="175">
<video class="video" controls playsinline preload="none" aria-label="Video de ese momento, con sonido si la cámara tiene" src="/clip?{html.escape(urlencode(paginas.tramo(e)))}"></video>
{paginas.opinar(e, f'<input type="hidden" name="id" value="{html.escape(e["id"])}"><input type="hidden" name="saltadas" value="{n}">')}
<p class="botones"><a class="boton segundo" href="/repaso?saltadas={n + 1}">No sé, saltear</a><a class="boton segundo" href="/historial/ver?{ver}">Ver la detección completa</a></p></section>""", "/repaso")


def foto(b, alt):
    """Va adentro de la página: así la foto de un ejemplo no necesita una dirección propia."""
    return f'<img src="data:image/jpeg;base64,{base64.b64encode(b).decode()}" alt="{html.escape(alt)}" loading="lazy" width="112" height="112">' if b else ""


def aprendido(q):
    camaras, desde = paginas.titulos(), saltadas_de(q)
    total = sum(n for n, in aprender.hacer("SELECT count(*) FROM marcas"))
    nombres = {}
    for x in aprender.hacer("SELECT nombre, camara, es, count(*) AS n FROM marcas WHERE nombre != '' GROUP BY 1, 2, 3 ORDER BY 1"):
        nombres.setdefault(x["nombre"], []).append(f"{paginas.en_palabras(x['es'])} en {camaras.get(x['camara'], x['camara'])}, {x['n']} {'ejemplo' if x['n'] == 1 else 'ejemplos'}{f'; faltan {aprender.MINIMO - x["n"]} para reconocerlo' if x['n'] < aprender.MINIMO else ''}")

    def un_nombre(k, n, donde):
        t = html.escape(n)
        return f"""<li><h3>{t}</h3><p>{html.escape(". ".join(donde))}.</p><form method="post" class="renglon"><input type="hidden" name="nombre" value="{t}"><p><label for="nuevo{k}">Cambiar el nombre<span class="oculto"> de {t}</span></label><input type="text" id="nuevo{k}" name="nuevo" maxlength="40" value="{t}" autocomplete="off"></p>
<button class="segundo" name="accion" value="renombrar">Cambiar<span class="oculto"> el nombre de {t}</span></button><button class="segundo" name="accion" value="olvidar">Olvidar<span class="oculto"> a {t}</span></button></form></li>"""

    def una(m):
        d = datetime.fromtimestamp(m["hora"])
        texto = f"{camaras.get(m['camara'], m['camara'])}: el sistema dijo {paginas.en_palabras(m['que'])}, y contestaste que {paginas.respuesta(m)}, el {d:%d/%m a las %H:%M}."
        t = html.escape(texto)
        return f"""<li><p>{t}</p>{foto(m["foto"], "Recorte de ese ejemplo")}<form method="post" class="botones"><input type="hidden" name="id" value="{html.escape(m["id"])}"><a class="boton segundo" href="/historial/ver?{html.escape(urlencode({"id": m["id"]}))}">Abrir<span class="oculto"> esa detección. {t}</span></a><button class="segundo" name="accion" value="borrar">Borrar la respuesta<span class="oculto">. {t}</span></button></form></li>"""
    lista = "".join(una(m) for m in aprender.hacer("SELECT * FROM marcas ORDER BY hora DESC LIMIT ? OFFSET ?", POR_PAGINA, desde))
    listo = {"borrar": "Borrada. Ya no aprende de esa respuesta.", "renombrar": "Nombre cambiado, también en el historial.", "olvidar": "Olvidado. Se borraron sus ejemplos y su nombre en el historial."}.get(q.get("hecho"), "")
    return marco("Lo que le enseñaste", f"""<p role="status" class="mensaje">{listo}</p>
<p class="ayuda">Cada respuesta sirve solo para la cámara donde se dio. Las falsas alarmas hacen que los dos modelos pidan más seguridad ante algo casi igual, con un tope: si uno de los dos está seguro de que es una persona, sigue siendo una persona. Si las respuestas se contradicen, no cambia nada.</p>
<p class="botones"><a class="boton" href="/repaso">Contestar más, en el Repaso</a><a class="boton segundo" href="/lugares">Estados de un lugar</a></p>
<section class="tarjeta"><h2>Cosas con nombre</h2>{f'<ul class="lista">{"".join(un_nombre(k, n, d) for k, (n, d) in enumerate(nombres.items()))}</ul>' if nombres else '<p class="vacio">Todavía ninguna. Se les pone nombre desde una detección del Historial que no sea una persona, en «Esto es…».</p>'}</section>
<section class="tarjeta"><h2>Respuestas: {total}</h2>{f'<ul class="lista">{lista}</ul>' if lista else '<p class="vacio">Todavía ninguna.</p>'}{f'<p><a class="boton segundo" href="/aprendido?saltadas={desde + POR_PAGINA}">Ver más viejas</a></p>' if total > desde + POR_PAGINA else ""}</section>""", "/aprendido")


def lugares(q):
    ahora = time.time()
    lista = "".join(f'<li><a href="/lugares/ver?id={l["id"]}"><strong>{html.escape(l["nombre"])}</strong><span>{html.escape(aprender.como_esta(l, ahora))}</span></a></li>' for l in aprender.como_dict("SELECT * FROM lugares ORDER BY nombre"))
    nuevo = ""
    if manda():
        fijas = {n: c["titulo"] for n, c in paginas.motor("estado")["camaras"].items() if not c["mueve"]}
        numero = lambda k, t: f'<p><label for="{k}">{t}</label><input type="number" id="{k}" name="{k}" min="0" max="100"></p>'
        nuevo = f"""<form method="post" class="tarjeta"><h2>Enseñarle un lugar nuevo</h2><p class="ayuda">Primero se elige qué parte de la imagen mirar. Después, en la página de ese lugar, se le dan ejemplos con un botón: al menos {aprender.MINIMO} de cada estado.</p>
<div class="fila"><label for="nombre">Nombre, por ejemplo: portón</label><input type="text" id="nombre" name="nombre" maxlength="40" autocomplete="off" required></div>
<div class="fila"><label for="estados">Estados, separados con comas. Por ejemplo: abierto, cerrado</label><input type="text" id="estados" name="estados" maxlength="200" autocomplete="off" required></div>
<div class="fila"><label for="camara">Cámara</label><select id="camara" name="camara">{opciones(paginas.titulos().items(), "")}</select></div>
<div class="fila"><label for="parte">Parte de la imagen. Cuanto más justa, mejor</label><select id="parte" name="parte" required>{opciones([("", "Elegí una"), *((k, v[0]) for k, v in partes(fijas).items()), ("area", "Un área que dibujo o escribo")], "")}</select></div>
<fieldset id="marcar"><legend>Área</legend><p class="ayuda">Arrastrá sobre la imagen de una esquina a la otra. También se puede escribir con números de 0 a 100: a lo ancho, de izquierda a derecha; en altura, de arriba hacia abajo.</p>
<div class="lienzo dibujando" id="lienzo"><img id="imagen" alt="Imagen de la cámara, para marcar el área" width="1280" height="720"></div><p role="status" id="marcada" data-falta="Falta tocar Crear el lugar."></p>
<div class="renglon">{"".join(numero(k, t) for k, t in zip(paginas.LADOS, ("Izquierda", "Derecha", "Arriba", "Abajo")))}</div></fieldset>
<button name="accion" value="crear">Crear el lugar</button></form><script type="module" src="/avisos/movimiento.js"></script>"""
    return marco("Estados de un lugar", f"""<p role="status" class="mensaje">{"Borrado, con todos sus ejemplos." if q.get("hecho") == "borrar" else ""}</p><p class="ayuda">Dice cómo está un lugar que alguien le enseñó, por ejemplo si un portón está abierto o cerrado. Es una ayuda y puede equivocarse. Cuando no está seguro, dice que no sabe.</p>
{f'<ul class="indice">{lista}</ul>' if lista else '<p class="vacio">Todavía no hay ninguno.</p>'}{nuevo}""", "/lugares" if manda() else "/")


def partes(fijas):
    """Las partes con palabras, y las zonas ya marcadas en las cámaras que no giran: {clave: (texto, izquierda, derecha, arriba, abajo)}."""
    zonas = ronda.leer_json("/datos/zonas.json", {})
    return {**paginas.PARTES, **{f"{n}:{i}": (f"Zona {z['nombre']}, de {titulo}", *(z[k] for k in ("desde", "hasta", "arriba", "abajo"))) for n, titulo in fijas.items() for i, z in enumerate(zonas.get(n, []))}}


def el_lugar(q):
    try:
        return aprender.un_lugar(paginas.numero(q.get("id", "")))
    except ValueError:
        return None


HECHO_LUGAR = {"crear": "Lugar creado. Ahora dale ejemplos: tocá el botón que diga cómo está en este momento.", "tomar": "Ejemplo anotado. En unos segundos aparece en la lista.", "sacar": "Ejemplo borrado.", "editar": "Cambios guardados."}


def ver_lugar(q):
    l = el_lugar(q)
    if not l:
        return cartel("Estados de un lugar", "Ese lugar no existe o ya se borró.", '<a class="boton segundo" href="/lugares">Ver los lugares</a>')
    ahora, t = time.time(), html.escape
    cambios = "".join(f"<li>{t(x['estado'])}, {paginas.dia_en_palabras(datetime.fromtimestamp(x['hora'])).lower()}, {datetime.fromtimestamp(x['hora']):%H:%M}, con {aprender.segura(x['seguro'])} de seguridad</li>" for x in aprender.hacer("SELECT * FROM cambios WHERE lugar = ? ORDER BY hora DESC LIMIT 30", l["id"]))
    cuerpo = f"""<p class="ve">Ahora: {t(aprender.como_esta(l, ahora))}</p><p class="ayuda">{t(paginas.titulos().get(l["camara"], l["camara"]))}. Mira cada {aprender.CADA} segundos, y un cambio cuenta cuando se repite {aprender.SOSTIENE} veces seguidas.</p>"""
    if manda():
        muestras = aprender.hacer("SELECT id, estado, hora, foto, noche, mal, v IS NULL AS falta FROM muestras WHERE lugar = ? ORDER BY id DESC", l["id"])
        cuantas = lambda x, noche: sum(m["estado"] == x and not m["falta"] and m["noche"] == noche for m in muestras)
        hay = "".join(f"<li>{t(x)}: {cuantas(x, 0)} de día y {cuantas(x, 1)} de noche, en blanco y negro</li>" for x in l["estados"])
        bien, dudas, mal = aprender.examen(aprender.ejemplos_de(l["id"]), l["estados"])
        prueba = f"<p>Probando cada ejemplo contra los demás: {bien} bien, {dudas} con dudas y {mal} mal.{' Se confunde: borrá los ejemplos equivocados, o armá el lugar de nuevo con una parte más chica de la imagen.' if mal else ' Le cuesta distinguirlos: dale más ejemplos, o probá con una parte más chica de la imagen.' if dudas > bien else ''}</p>" if bien + dudas + mal >= 2 * aprender.MINIMO else ""

        def ejemplo(m):
            d = f"{m['estado']}, {datetime.fromtimestamp(m['hora']):%d/%m a las %H:%M}"
            como = f"No sirvió. {m['mal']}" if m["mal"] else "Todavía no lo miré." if m["falta"] else ("De noche." if m["noche"] else "De día.")
            return f"""<li><p>{t(d)}. {t(como)}</p>{foto(None if m["falta"] else m["foto"], "Ejemplo de " + d)}<form method="post"><input type="hidden" name="muestra" value="{m["id"]}"><button class="segundo" name="accion" value="sacar">Borrar este ejemplo<span class="oculto">: {t(d)}</span></button></form></li>"""
        cuerpo += f"""<section class="tarjeta"><h2>Enseñarle</h2><p class="ayuda">Tocá el botón solo cuando estés seguro de cómo está en este momento. Necesita al menos {aprender.MINIMO} ejemplos de cada estado con luz de día, y otros {aprender.MINIMO} de cada uno para poder contestar de noche. Conviene que sean de distintas horas.</p>
<form method="post" class="botones"><input type="hidden" name="accion" value="tomar">{"".join(f'<button name="estado" value="{t(x)}">Ahora está {t(x)}</button>' for x in l["estados"])}</form>
<h3>Ejemplos que tiene</h3><ul class="lista">{hay}</ul>{prueba}{f'<details class="filtro"><summary>Ver o borrar los ejemplos</summary><ul class="lista">{"".join(map(ejemplo, muestras))}</ul></details>' if muestras else ""}</section>"""
    cuerpo += f"""<section class="tarjeta"><h2>Cambios anotados</h2>{f'<ul class="lista">{cambios}</ul>' if cambios else '<p class="vacio">Todavía ninguno.</p>'}</section>"""
    if manda():
        cuerpo += f"""<section class="tarjeta"><h2>Nombre y avisos</h2><form method="post"><div class="fila"><label for="nombre">Nombre</label><input type="text" id="nombre" name="nombre" maxlength="40" autocomplete="off" required value="{t(l["nombre"])}"></div>
{"".join(f'<div class="fila"><label for="estado{k}">Estado {k + 1}</label><input type="text" id="estado{k}" name="estado{k}" maxlength="30" autocomplete="off" required value="{t(x)}"></div>' for k, x in enumerate(l["estados"]))}
<div class="fila"><label for="avisa">Avisar al teléfono, a cualquier hora</label><select id="avisa" name="avisa">{opciones([("", "No avisar"), ("*", "Con cada cambio"), *((str(k), f"Solo cuando pase a {x}") for k, x in enumerate(l["estados"]))], str(l["estados"].index(l["avisa"])) if l["avisa"] in l["estados"] else l["avisa"])}</select></div><button name="accion" value="editar">Guardar</button></form></section>
<section class="tarjeta"><h2>Borrar este lugar</h2><p>Se borran sus ejemplos y sus cambios anotados. No se puede deshacer.</p><form method="post"><div class="fila">{llave("seguro", "seguro", "Sí, quiero borrar este lugar", False)}</div><button class="segundo" name="accion" value="borrar">Borrar el lugar</button></form></section>"""
    return marco("Lugar: " + l["nombre"], f"""<p role="status" class="mensaje">{HECHO_LUGAR.get(q.get("hecho"), "")}</p>{cuerpo}
<p><a class="boton segundo" href="/lugares">Volver a los lugares</a></p>""", "/lugares" if manda() else "/")


def imagen(camara, gira):
    """(la imagen de este momento, hacia dónde miraba si gira). Si se está moviendo no sirve: ese lugar de la imagen sería otro."""
    antes = aprender.hacia(camara) if gira else None
    if gira and not antes:
        raise Falta("La cámara se está moviendo, o no se sabe hacia dónde mira. Esperá a que quede quieta en su lugar.")
    try:
        with urlopen(f"{paginas.MOTOR}/api/{camara}/latest.jpg", timeout=10) as r:
            b = r.read()
    except OSError:
        raise Falta("La cámara no manda imagen en este momento.") from None
    if gira and aprender.hacia(camara) != antes:
        raise Falta("La cámara se movió justo ahora. Esperá a que quede quieta en su lugar.")
    return b, antes


def crear(uno):
    camaras = paginas.motor("estado")["camaras"]
    nombre, camara, parte = aprender.nombre_limpio(uno("nombre")), uno("camara"), uno("parte")
    estados = []
    for x in uno("estados").split(","):
        if (x := aprender.nombre_limpio(x, 30)) and x.casefold() not in [y.casefold() for y in estados]:
            estados.append(x)
    fijas = {n: c["titulo"] for n, c in camaras.items() if not c["mueve"]}
    if ":" in parte:
        camara = parte.split(":")[0]
    area = paginas.un_area({k: uno(k) for k in paginas.LADOS}) if parte == "area" else list(partes(fijas)[parte][1:]) if parte in partes(fijas) else None
    for falta, texto in ((not nombre, "Falta el nombre."), (camara not in camaras, "No existe esa cámara."), (not 2 <= len(estados) <= 6, "Hacen falta entre dos y seis estados distintos, separados con comas."),
                         (not area, "Falta elegir la parte de la imagen, o completar los cuatro números del área."), (len(aprender.hacer("SELECT id FROM lugares")) >= aprender.LUGARES, f"Hay {aprender.LUGARES} lugares, que es el máximo. Borrá alguno.")):
        if falta:
            raise Falta(texto)
    b, donde = imagen(camara, camara not in fijas)
    i = aprender.hacer("INSERT INTO lugares(nombre, camara, area, estados, donde) VALUES(?,?,?,?,?) RETURNING id", nombre, camara, json.dumps(area), json.dumps(estados, ensure_ascii=False), json.dumps(donde))[0]["id"]
    if donde:
        aprender.hacer("INSERT INTO vistas(lugar, foto) VALUES(?,?)", i, b)
    return i


def tomar(l, estado):
    if estado not in l["estados"]:
        raise Falta("Ese estado no existe.")
    if aprender.hacer("SELECT 1 FROM muestras WHERE lugar = ? AND estado = ? AND hora > ? AND mal IS NULL", l["id"], estado, time.time() - 60):
        raise Falta(f"Ya tomé un ejemplo de {estado} hace menos de un minuto. Otro igual no enseña nada nuevo: probá en un rato.")
    b, donde = imagen(l["camara"], bool(l["donde"]))
    if l["donde"] and not aprender.misma_vista(l["donde"], donde):
        raise Falta("La cámara ahora apunta a otro lado, y los ejemplos de este lugar no sirven ahí. Volvé a apuntarla como estaba, o borrá este lugar y armalo de nuevo.")
    aprender.hacer("INSERT INTO muestras(lugar, estado, hora, foto) VALUES(?,?,?,?)", l["id"], estado, time.time(), b)
    aprender.hacer("DELETE FROM muestras WHERE id IN (SELECT id FROM muestras WHERE lugar = ? AND estado = ? ORDER BY id DESC LIMIT -1 OFFSET ?)", l["id"], estado, EJEMPLOS)


def editar(l, uno):
    nombre, nuevos = aprender.nombre_limpio(uno("nombre")), [aprender.nombre_limpio(uno(f"estado{k}"), 30) for k in range(len(l["estados"]))]
    if not nombre or not all(nuevos) or len({x.casefold() for x in nuevos}) < len(nuevos):
        raise Falta("El nombre y los estados no pueden quedar vacíos, ni repetirse los estados.")
    avisa = uno("avisa")
    avisa = nuevos[int(avisa)] if avisa in [str(k) for k in range(len(nuevos))] else "*" if avisa == "*" else ""
    pasa = "CASE estado " + "WHEN ? THEN ? " * len(nuevos) + "ELSE estado END"  # todos juntos: intercambiar dos nombres no los mezcla
    pares = [x for par in zip(l["estados"], nuevos) for x in par]
    aprender.hacer(f"UPDATE muestras SET estado = {pasa} WHERE lugar = ?", *pares, l["id"])
    aprender.hacer(f"UPDATE cambios SET estado = {pasa} WHERE lugar = ?", *pares, l["id"])
    aprender.hacer(f"UPDATE lugares SET nombre = ?, avisa = ?, estados = ?, ahora = '', estado = {pasa} WHERE id = ?", nombre, avisa, json.dumps(nuevos, ensure_ascii=False), *pares, l["id"])


def pedido(ruta, q, uno):
    """Lo que se pide con los botones de estas páginas. Devuelve a dónde ir después."""
    accion = uno("accion")
    if ruta == "/repaso" and accion in ("falsa", "real", "otra", "nombre", "borrar"):
        e = next(iter(paginas.motor("events?" + urlencode({"id": uno("id") or "-"}))), None)
        if not e:
            raise Falta("Esa detección ya no está.")
        return "/repaso?" + urlencode({"saltadas": saltadas_de({"saltadas": uno("saltadas") or "0"}), "hecho": paginas.calificar(e, accion, uno)})
    if ruta == "/aprendido":
        if accion == "borrar" and (m := aprender.marca(uno("id"))):
            paginas.deshacer(m)
        elif accion in ("renombrar", "olvidar") and uno("nombre"):
            nuevo = aprender.nombre_limpio(uno("nuevo")) if accion == "renombrar" else ""
            if accion == "renombrar" and not nuevo:
                raise Falta("Falta el nombre nuevo.")
            if nuevo:
                aprender.hacer("UPDATE marcas SET nombre = ? WHERE nombre = ?", nuevo, uno("nombre"))
            else:
                for m in aprender.hacer("SELECT * FROM marcas WHERE nombre = ?", uno("nombre")):
                    paginas.deshacer(m)
            paginas.motor("nombres", "POST", json.dumps({"de": uno("nombre"), "a": nuevo}).encode())
        else:
            raise ValueError("no existe ese pedido")
        return "/aprendido?hecho=" + accion
    if ruta == "/lugares" and accion == "crear":
        return f"/lugares/ver?id={crear(uno)}&hecho=crear"
    if ruta == "/lugares/ver" and (l := el_lugar(q)):
        if accion == "tomar":
            tomar(l, uno("estado"))
        elif accion == "sacar":
            aprender.hacer("DELETE FROM muestras WHERE lugar = ? AND id = ?", l["id"], paginas.numero(uno("muestra")))
        elif accion == "editar":
            editar(l, uno)
        elif accion == "borrar":
            if not uno("seguro"):
                raise Falta("El lugar no se borró. Para borrarlo, primero marcá la casilla que dice: Sí, quiero borrar este lugar.")
            for tabla in ("muestras", "vistas", "cambios"):
                aprender.hacer(f"DELETE FROM {tabla} WHERE lugar = ?", l["id"])
            aprender.hacer("DELETE FROM lugares WHERE id = ?", l["id"])
            return "/lugares?hecho=borrar"
        else:
            raise ValueError("no existe ese pedido")
        return f"/lugares/ver?id={l['id']}&hecho={accion}"
    raise ValueError("no existe ese pedido")


PAGINAS = {"/repaso": repaso, "/aprendido": aprendido, "/lugares": lugares, "/lugares/ver": ver_lugar}


def probar():
    import io, tempfile
    antes = aprender.ARCHIVO, aprender.DATOS, paginas.motor, paginas.urlopen, globals()["urlopen"]
    acceso.permiso, t, mandados, foto_ = "todo", time.time() - 3600, [], [b"foto"]
    ev = lambda i, **k: {"id": i, "camera": "c1", "label": "person", "era": None, "sub_label": None, "start_time": t, "end_time": t + 9, "descartada": False, "data": {"top_score": .8, "description": None}, **k}
    eventos = [ev("1-a"), ev("2-b"), ev("3-c", descartada=True), ev("4-d", label="grito"), ev("5-e", label="bird"), ev("6-f", end_time=None), ev("7-a", data={"top_score": .8, "description": "Marcada a mano: era de verdad."}), ev("8-b", label="dog", caja=[0, 0, .1, .1])]

    def motor(ruta, metodo="GET", datos=None, **k):
        if ruta == "faces":
            return {"train": []}
        if metodo == "POST":
            mandados.append((ruta, json.loads(datos)))
            return {}
        if ruta == "estado":
            return {"camaras": {"c1": {"titulo": "Patio <x>", "mueve": False}, "g": {"titulo": "Gira", "mueve": True}}}
        return [e for e in eventos if f"id={e['id']}" in ruta] if "events?id=" in ruta else eventos

    def foto_de(r, **k):
        if foto_[0] is None:
            raise OSError("sin imagen")
        return io.BytesIO(foto_[0])

    ir = lambda ruta, q={}, **f: pedido(ruta, q, lambda k: f.get(k, ""))

    def falta(texto, *a, **k):
        try:
            ir(*a, **k)
        except Falta as x:
            assert texto in str(x), x
            return True
        raise AssertionError(texto)

    with tempfile.TemporaryDirectory() as d:
        aprender.ARCHIVO, aprender.DATOS, paginas.motor, paginas.urlopen = d + "/a.db", d, motor, foto_de
        globals()["urlopen"] = foto_de
        for i, clip, placa in (("1-a", .4, .9), ("2-b", .3, .45), ("3-c", .001, None)):
            aprender.hacer("INSERT INTO miradas VALUES(?,?,?,?)", i, t, clip, placa)
        assert [e["id"] for e, *_ in por_repasar(time.time())] == ["2-b", "3-c", "1-a", "8-b"]  # sin pájaros, ni sonidos que no avisaron, ni lo que sigue o ya se contestó
        aprender.anotar_aviso("4-d")
        assert [e["id"] for e, *_ in por_repasar(time.time())][0] == "4-d"
        h = repaso({})
        assert "oír un grito" in h and "salió un aviso" in h and "Era otra cosa" not in h and "/repaso?saltadas=1" in h and "En esta el sistema dudó" in repaso({"saltadas": "1"}) and "y después la descartó" in repaso({"saltadas": "2"})
        assert "Salteaste 5" in repaso({"saltadas": "9"}) and "oír" in repaso({"saltadas": '"><x>'}) and "arriba a la izquierda" in repaso({"saltadas": "4"})
        assert ir("/repaso", id="2-b", accion="falsa", saltadas="1") == "/repaso?saltadas=1&hecho=falsa" and "2-b" not in [e["id"] for e, *_ in por_repasar(time.time())] and falta("ya no está", "/repaso", id="9-z", accion="falsa")
        ir("/repaso", id="8-b", accion="nombre", nombre="Toby <x>")
        h = aprendido({})
        assert "Respuestas: 2" in h and "un perro en Patio &lt;x&gt;, 1 ejemplo; faltan 2" in h and "contestaste que era una falsa alarma" in h and "<x>" not in h and h.count("data:image") == 2
        ir("/aprendido", accion="renombrar", nombre="Toby <x>", nuevo="Tobi")
        assert mandados[-1] == ("nombres", {"de": "Toby <x>", "a": "Tobi"}) and "Tobi" in aprendido({}) and falta("nombre nuevo", "/aprendido", accion="renombrar", nombre="Tobi", nuevo=" ")
        ir("/aprendido", accion="olvidar", nombre="Tobi"), ir("/aprendido", accion="borrar", id="2-b")
        assert "Respuestas: 0" in aprendido({}) and mandados[-1] == ("events/2-b/description", {"description": None, "descartada": False})

        bien = dict(accion="crear", nombre="Portón <x>", camara="c1", parte="02", estados="abierto, cerrado, Abierto, <x>")
        for texto, cambio in (("Falta el nombre", {"nombre": " "}), ("No existe esa cámara", {"camara": "../x"}), ("entre dos y seis", {"estados": "abierto, ABIERTO"}), ("Falta elegir la parte", {"parte": ""}), ("Falta elegir la parte", {"parte": "area", "izquierda": "9", "derecha": "3", "arriba": "0", "abajo": "9"}), ("moviendo", {"camara": "g"})):
            assert falta(texto, "/lugares", **{**bien, **cambio})
        assert ir("/lugares", **bien) == "/lugares/ver?id=1&hecho=crear" and aprender.un_lugar(1)["estados"] == ["abierto", "cerrado", "<x>"]
        q = {"id": "1"}
        h = ver_lugar(q)
        assert h.count("Ahora está ") == 3 and "no sé: todavía no lo miré" in h and "<x>" not in h + lugares({}) and "Mirando" not in h
        ir("/lugares/ver", q, accion="tomar", estado="abierto")
        assert "Todavía no lo miré" in ver_lugar(q) and falta("menos de un minuto", "/lugares/ver", q, accion="tomar", estado="abierto") and falta("no existe", "/lugares/ver", q, accion="tomar", estado="x")
        foto_[0] = None
        assert falta("no manda imagen", "/lugares/ver", q, accion="tomar", estado="cerrado")
        foto_[0] = b"foto"
        for k, (x, v) in enumerate([("abierto", [1, 0]), ("cerrado", [.95, .31])] * 3):
            aprender.hacer("INSERT INTO muestras(lugar, estado, hora, foto, v, noche) VALUES(1, ?, 1, ?, ?, 0)", x, b"x", aprender.guardado(v))
        assert "abierto: 3 de día y 0 de noche" in ver_lugar(q)
        ir("/lugares/ver", q, accion="editar", nombre="Portón", estado0="cerrado", estado1="abierto", estado2="roto", avisa="1")  # estaban al revés: se intercambian
        l = aprender.un_lugar(1)
        assert l["estados"] == ["cerrado", "abierto", "roto"] and l["avisa"] == "abierto" and [m[0] for m in aprender.hacer("SELECT estado FROM muestras ORDER BY id")] == ["cerrado", "cerrado", "abierto"] + ["cerrado", "abierto"] * 2 and 'value="1" selected' in ver_lugar(q)
        assert falta("repetirse", "/lugares/ver", q, accion="editar", nombre="a", estado0="x", estado1="X", estado2="y")
        ir("/lugares/ver", q, accion="sacar", muestra="1")
        assert len(aprender.hacer("SELECT id FROM muestras")) == 6

        aprender.camaras.guardar(d + "/ronda/g/mirando.json", [.2, .1, .3, .4])  # una que gira, quieta en su lugar
        i = {"id": ir("/lugares", **{**bien, "camara": "g"}).split("id=")[1][0]}
        assert aprender.un_lugar(2)["donde"] and len(aprender.hacer("SELECT id FROM vistas")) == 1 and ir("/lugares/ver", i, accion="tomar", estado="abierto")
        for mira, texto in (([.5, .1, .3, .4], "apunta a otro lado"), (None, "moviendo")):
            aprender.camaras.guardar(d + "/ronda/g/mirando.json", mira)
            assert falta(texto, "/lugares/ver", i, accion="tomar", estado="cerrado")

        del acceso.permiso  # quien solo mira: el estado, y ningún control
        h = ver_lugar(q) + lugares({})
        assert "<form" not in h and "Portón" in h and "data:image" not in h and "/ajustes" not in h
        acceso.permiso = "todo"
        assert falta("casilla", "/lugares/ver", q, accion="borrar") and ir("/lugares/ver", q, accion="borrar", seguro="on") == "/lugares?hecho=borrar"
        assert "no existe" in ver_lugar(q) and "no existe" in ver_lugar({"id": "x"}) and not aprender.hacer("SELECT 1 FROM muestras WHERE lugar = 1") and aprender.un_lugar(2)
        for a in (("/lugares/ver", q), ("/lugares/ver", i), ("/lugares",), ("/aprendido",), ("/repaso",)):
            try:
                ir(*a, accion="x")
            except Falta:
                raise
            except ValueError:
                continue
            raise AssertionError(a)
    aprender.ARCHIVO, aprender.DATOS, paginas.motor, paginas.urlopen, globals()["urlopen"] = antes
    del acceso.permiso
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
