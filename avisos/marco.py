"""Lo que comparten todas las páginas: el esqueleto, el menú y los controles."""
import html, threading

MENU = (  # (dirección, nombre, dibujo): solo lo de todos los días; el resto vive en Ajustes
    ("/", "Cámaras", '<path d="M4 7h11v10H4zM15 11l5-3v8l-5-3"/>'),
    ("/historial", "Historial", '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>'),
    ("/grabaciones", "Grabaciones", '<circle cx="12" cy="12" r="8"/><path d="M10.5 9l4.5 3-4.5 3z"/>'),
    ("/ajustes", "Ajustes", '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>'))
GRUPOS_AJUSTES = (
    ("Avisos", (("/avisos/", "Avisos y horarios", "Cuándo avisa al teléfono, y cuántos días se guarda el video."), ("/avisos/navegador", "Avisos en este aparato", "Recibir los avisos directo en el teléfono o la PC, sin otra aplicación."),
                ("/avisos/zonas", "Lugares del piso", "Pintar qué partes son restringidas, públicas u otras, y cuándo puede haber gente."), ("/avisos/buscados", "Avisarme si aparece", "Un aviso cuando se vea algo que describas, a cualquier hora."))),
    ("Cámaras", (("/avisos/rondas", "Cámaras que giran", "Adónde apunta cada una, o qué áreas recorre, y si cambió algo."), ("/avisos/ia", "Lo que ve la IA", "En vivo, todo lo que reconoce cada cámara."), ("/avisos/ignorado", "Movimiento que se ignora", "Pintadas de verde, las partes donde algo se mueve siempre, como un árbol, y ya no llaman la atención."), ("/telefono", "Usar este teléfono como cámara", "Dejar un teléfono fijo, mirando un lugar, como una cámara más."))),
    ("Enseñarle", (("/repaso", "Repaso", "Contestar si acertó en lo que vio, de a una, para que aprenda."), ("/aprendido", "Lo que le enseñaste", "Las respuestas y los nombres que aprendió, para verlos o borrarlos."),
                   ("/avisos/caras", "Caras conocidas", "Las personas que reconoce por el nombre."), ("/lugares", "Estados de un lugar", "Enseñarle a decir, por ejemplo, si un portón está abierto o cerrado."))),
    ("Acceso", (("/cuenta", "Cuenta", "Cambiar la clave, cerrar la sesión y descargar la aplicación para Android."), ("/personas", "Quiénes pueden entrar", "Agregar o quitar gente, y qué puede hacer cada uno."))))
AJUSTES = tuple(x for _, xs in GRUPOS_AJUSTES for x in xs)


CUENTA = "/cuenta", "Cuenta", '<circle cx="12" cy="8" r="4"/><path d="M4 20c1-4 4-6 8-6s7 2 8 6"/>'  # para quien solo mira, en lugar de Ajustes
acceso = threading.local()  # .permiso: el de quien hizo este pedido. Lo pone la clase Web; sin eso, lo de menos


def manda():
    """Si quien pide puede cambiar cosas. Usarlo en una página solo esconde el control: quien lo impide es Web.permitido."""
    return getattr(acceso, "permiso", "") == "todo"


def marco(titulo, contenido, aca="", ingreso=True, h1="", volver=None):
    """aca: qué página es, para marcarla en el menú. volver: (dirección, nombre) de la página de arriba, si esta es interna de aca. h1: el título que se muestra, si es distinto del de la pestaña."""
    ajuste = any(r == aca for r, *_ in AJUSTES)
    partes = MENU if manda() else (*MENU[:-1], CUENTA)
    fin, nombre, _ = partes[-1]
    menu = "".join(f'<li><a href="{r}"{" aria-current=page" if r == aca and not volver else " aria-current=true" if r == aca or ajuste and r == fin else ""}>'
                   f'<svg viewBox="0 0 24 24" aria-hidden="true">{d}</svg>{t}</a></li>' for r, t, d in partes)
    menu = f'<nav class="menu" aria-label="Secciones"><ul>{menu}</ul></nav>' if ingreso else ""
    arriba, nombre = volver or ((fin, nombre) if ajuste and aca != fin else ("", ""))
    volver = f'<p class="volver"><a href="{html.escape(arriba)}">Volver a {html.escape(nombre)}</a></p>' if arriba else ""
    return f"""<!DOCTYPE html><html lang="es-AR"><head><meta charset="utf-8"><title>{html.escape(titulo)} - AIcam</title>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#0f1b21" media="(prefers-color-scheme: dark)">
<link rel="icon" href="/avisos/icono.svg" type="image/svg+xml"><link rel="manifest" href="/avisos/app.json"><link rel="preload" href="/avisos/letra.woff2" as="font" type="font/woff2" crossorigin><link rel="stylesheet" href="/avisos/estilo.css"><script type="module" src="/avisos/mensaje.js"></script></head>
<body{"" if ingreso else ' class="afuera"'}><a class="saltar" href="#contenido">Ir al contenido</a>{menu}<main id="contenido" tabindex="-1">{volver}<h1 id="titulo">{h1 or html.escape(titulo)}</h1>{contenido}</main></body></html>"""


def ajustes(q):
    return marco("Ajustes", "".join(f'<section class="tarjeta"><h2>{g}</h2><ul class="indice">' + "".join(f'<li><a href="{r}"><strong>{t}</strong><span>{d}</span></a></li>' for r, t, d in xs) + "</ul></section>" for g, xs in GRUPOS_AJUSTES), "/ajustes")


def cartel(titulo, texto, boton="", ingreso=True):
    return marco(titulo, f'<section class="tarjeta"><p>{texto}</p>{boton}</section>', ingreso=ingreso)


def llave(id, nombre, texto, prendida):
    return f"""<label class="llave" for="{id}"><input type="checkbox" role="switch" id="{id}" name="{nombre}"{" checked" if prendida else ""}> {texto}</label>"""


def opciones(todas, elegida):
    """[(valor, texto)] para un desplegable."""
    return "".join(f'<option value="{html.escape(str(v))}"{" selected" if str(v) == str(elegida) else ""}>{html.escape(t)}</option>' for v, t in todas)
