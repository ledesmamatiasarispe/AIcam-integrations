"""Lo que comparten todas las páginas: el esqueleto, el menú y los controles."""
import html, threading

MENU = (  # (dirección, nombre, dibujo): solo lo de todos los días; el resto vive en Ajustes
    ("/", "Cámaras", '<path d="M4 7h11v10H4zM15 11l5-3v8l-5-3"/>'),
    ("/historial", "Historial", '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>'),
    ("/grabaciones", "Grabaciones", '<circle cx="12" cy="12" r="8"/><path d="M10.5 9l4.5 3-4.5 3z"/>'),
    ("/ajustes", "Ajustes", '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>'))
GRUPOS_AJUSTES = (  # (dirección, nombre, qué se hace ahí, dibujo): cada uno es un botón
    ("Avisos", (
        ("/avisos/", "Avisos y horarios", "A qué horas avisa, por qué sonidos, y mandar una prueba", '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4"/>'),
        ("/avisos/navegador", "Avisos en este aparato", "Prender o apagar los que llegan acá", '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 17h2"/>'),
        ("/avisos/zonas", "Lugares del piso", "Pintar zonas restringidas o públicas, y elegir su alerta y su voz", '<path d="M12 21c4-4.5 6.5-7.5 6.5-11a6.5 6.5 0 0 0-13 0c0 3.5 2.5 6.5 6.5 11z"/><circle cx="12" cy="10" r="2"/>'),
        ("/avisos/presencia", "Modo casa automático", "Que cambie solo cuando llegás o te vas", '<path d="M3 11l9-8 9 8M5 9.5V20h14V9.5M9.5 20v-6h5v6"/>'),
        ("/avisos/buscados", "Avisarme si aparece", "Algo que describas, como un auto rojo", '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L20 20"/>'))),
    ("Cámaras", (
        ("/avisos/grabacion", "Grabación y detección", "Cuántos días se guarda el video, y qué se reconoce", '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="12" cy="12" r="3"/>'),
        ("/avisos/rondas", "Cámaras que giran", "Adónde apuntan, qué áreas recorren y su imagen 360", '<path d="M20 12a8 8 0 1 1-2.5-5.8M20 3v4h-4"/><circle cx="12" cy="12" r="2"/>'),
        ("/avisos/ia", "Lo que ve la IA", "En vivo, lo que reconoce cada cámara", '<path d="M2 12c3-5 6-7 10-7s7 2 10 7c-3 5-6 7-10 7s-7-2-10-7z"/><circle cx="12" cy="12" r="3"/>'),
        ("/avisos/ignorado", "Movimiento que se ignora", "Qué partes ignora cada cámara, y prenderlo o apagarlo", '<path d="M12 21v-9M12 3l6 8H6zM12 8l7 9H5z"/>'),
        ("/telefono", "Usar este teléfono como cámara", "Dejarlo fijo, para que grabe y avise", '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M8 6l1.5-2h5L16 6"/><circle cx="12" cy="12.5" r="3.5"/>'))),
    ("Enseñarle a la IA", (
        ("/repaso", "Repaso", "Contestar si acertó en lo que vio u oyó", '<path d="M4 12l5 5L20 6"/>'),
        ("/aprendido", "Lo que le enseñaste", "Tus respuestas y las cosas con nombre, para corregirlas", '<path d="M12 6c-2-2-5-2-8-2v14c3 0 6 0 8 2 2-2 5-2 8-2V4c-3 0-6 0-8 2zM12 6v14"/>'),
        ("/avisos/caras", "Caras conocidas", "Cargar personas, y ponerles nombre a las caras vistas", '<circle cx="12" cy="12" r="9"/><path d="M9 10h.01M15 10h.01M8.5 14.5c2 2 5 2 7 0"/>'),
        ("/lugares", "Estados de un lugar", "Que diga si un portón está abierto o cerrado", '<path d="M5 21V3h11v18M3 21h18M12.5 12h.01"/>'))),
    ("Acceso y copias", (
        ("/avisos/perfil", "Copias de la configuración", "Las guarda cada teléfono, para restaurarlas", '<path d="M8 8V4h12v12h-4"/><rect x="4" y="8" width="12" height="12" rx="2"/>'),
        ("/cuenta", "Cuenta", "Cambiar la clave, cerrar sesiones y bajar la aplicación", '<circle cx="12" cy="8" r="4"/><path d="M4 20c1-4 4-6 8-6s7 2 8 6"/>'),
        ("/personas", "Quiénes pueden entrar", "Agregar o quitar gente, y sus permisos", '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 19c.7-3.5 3-5 6.5-5s5.8 1.5 6.5 5M16 5a3.5 3.5 0 0 1 0 6.500M18 14.500c2 .7 3 2.2 3.5 4.5"/>'))))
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
    boton = lambda r, t, d, dibujo: f'<li><a href="{r}"><svg viewBox="0 0 24 24" aria-hidden="true">{dibujo}</svg><strong>{t}</strong> <span>{d}</span></a></li>'
    return marco("Ajustes", "".join(f'<section class="tarjeta"><h2>{g}</h2><ul class="tablero">{"".join(boton(*x) for x in xs)}</ul></section>' for g, xs in GRUPOS_AJUSTES), "/ajustes")


def cartel(titulo, texto, boton="", ingreso=True):
    return marco(titulo, f'<section class="tarjeta"><p>{texto}</p>{boton}</section>', ingreso=ingreso)


def llave(id, nombre, texto, prendida):
    return f"""<label class="llave" for="{id}"><input type="checkbox" role="switch" id="{id}" name="{nombre}"{" checked" if prendida else ""}> {texto}</label>"""


def opciones(todas, elegida):
    """[(valor, texto)] para un desplegable."""
    return "".join(f'<option value="{html.escape(str(v))}"{" selected" if str(v) == str(elegida) else ""}>{html.escape(t)}</option>' for v, t in todas)
