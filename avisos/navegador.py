"""Avisos directos al navegador del teléfono o la PC, sin otra aplicación. El texto va cifrado: ni Google, ni Apple, ni Mozilla, que lo reparten, pueden leerlo.
Uso: navegador.py probar"""
import base64, json, os, re, secrets, sys, threading, time
from urllib.parse import urlsplit
import camaras

ARCHIVO, CLAVE = "/datos/ingreso/navegadores.json", "/datos/ingreso/avisos-navegador.pem"  # {id: {usuario, aparato, desde, sub}}
# solo los servicios de los navegadores: la dirección la manda la página, y este programa le va a escribir
SERVICIOS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com", ".push.apple.com", ".notify.windows.com")
candado = threading.Lock()


def clave():
    """La que identifica a este sistema ante los navegadores. Se crea sola la primera vez."""
    from py_vapid import Vapid
    with candado:
        if not os.path.exists(CLAVE):
            v = Vapid()
            v.generate_keys()
            with open(os.open(CLAVE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(v.private_pem())
        return Vapid.from_file(CLAVE)


def publica():
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return base64.urlsafe_b64encode(clave().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)).rstrip(b"=").decode()


def revisar(texto):
    """Lo que manda el navegador al aceptar los avisos, ya limpio, o ValueError."""
    try:
        d = json.loads(texto)
        u, claves = urlsplit(d["endpoint"]), {k: d["keys"][k] for k in ("p256dh", "auth")}
        bien = u.scheme == "https" and u.port in (None, 443) and not u.username and any(u.hostname == s or s[0] == "." and u.hostname.endswith(s) for s in SERVICIOS) and len(d["endpoint"]) < 1000 \
            and all(re.fullmatch(r"[\w=-]{10,200}", v) for v in claves.values())
    except (ValueError, KeyError, TypeError, AttributeError):
        bien = False
    if not bien:
        raise ValueError("Este navegador no se pudo anotar.")
    return {"endpoint": d["endpoint"], "keys": claves}


def aparato(agente):
    """Un nombre para reconocerlo en la lista."""
    donde = next((n for k, n in (("Android", "teléfono Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "PC con Windows"), ("Mac OS", "Mac"), ("Linux", "PC con Linux")) if k in agente), "otro aparato")
    con = next((n for k, n in (("Edg", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")) if k in agente), "un navegador")
    return f"{con} en {donde}"


def anotar(usuario, sub, agente):
    with candado:
        todos = {i: n for i, n in camaras.leer(ARCHIVO).items() if n["sub"]["endpoint"] != sub["endpoint"]}
        if len(todos) >= 20:
            raise ValueError("Hay 20 aparatos anotados, que es el máximo. Quitá alguno.")
        i = secrets.token_hex(6)
        camaras.guardar(ARCHIVO, {**todos, i: {"usuario": usuario, "aparato": aparato(agente), "desde": time.time(), "sub": sub}})
    return i


def quitar(*ids):
    with candado:
        camaras.guardar(ARCHIVO, {i: n for i, n in camaras.leer(ARCHIVO).items() if i not in ids})


def quitar_de(usuario):
    with candado:
        camaras.guardar(ARCHIVO, {i: n for i, n in camaras.leer(ARCHIVO).items() if n["usuario"] != usuario})


def mandar(titulo, texto, ir="/", solo=None, nivel="fuerte"):
    """Lo manda a todos los aparatos anotados. Devuelve a cuántos llegó. Los que ya no existen se quitan solos."""
    todos, bien = {i: n for i, n in camaras.leer(ARCHIVO).items() if solo in (None, i)}, 0
    if not todos:
        return 0
    from pywebpush import WebPushException, webpush
    for i, n in todos.items():
        try:
            webpush(n["sub"], json.dumps({"titulo": titulo, "texto": texto, "ir": ir, "nivel": nivel}), clave(), {"sub": "mailto:avisos@example.com"}, ttl=3600, timeout=10, headers={"Urgency": "high"})
            bien += 1
        except WebPushException as x:
            if x.response is not None and x.response.status_code in (404, 410):
                quitar(i)
            else:
                print("navegador:", x.response is not None and x.response.status_code, file=sys.stderr, flush=True)
        except Exception as x:  # sin red: que no frene a los demás
            print("navegador:", type(x).__name__, file=sys.stderr, flush=True)
    return bien


def probar():
    global ARCHIVO, CLAVE
    import tempfile
    from http.server import BaseHTTPRequestHandler, HTTPServer
    buena = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "B" * 87, "auth": "A" * 22}}
    assert revisar(json.dumps({**buena, "expirationTime": None})) == buena
    for malo in ("", "3", "{}", *(json.dumps({**buena, "endpoint": u}) for u in ("http://fcm.googleapis.com/x", "https://motor:5000/x", "https://fcm.googleapis.com.malo.com/x", "https://malopush.apple.com/x", "https://a@fcm.googleapis.com/", 5)), json.dumps({**buena, "keys": {"p256dh": "<", "auth": "x"}})):
        try:
            revisar(malo)
        except ValueError:
            continue
        raise AssertionError(malo)
    assert aparato("Mozilla/5.0 (Linux; Android 14) Chrome/140 Mobile Safari/537") == "Chrome en teléfono Android" and aparato("") == "un navegador en otro aparato"
    import http_ece
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    suya, secreto, llego, codigo = ec.generate_private_key(ec.SECP256R1()), os.urandom(16), [], [201]
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    class S(BaseHTTPRequestHandler):
        def do_POST(s):
            llego.append((s.headers, s.rfile.read(int(s.headers["Content-Length"]))))
            s.send_response(codigo[0])
            s.end_headers()

        def log_message(s, *a):
            pass

    h = HTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=h.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as d:
        ARCHIVO, CLAVE = d + "/n.json", d + "/c.pem"
        assert mandar("a", "b") == 0 and len(publica()) == 87 and publica() == publica() and os.stat(CLAVE).st_mode & 0o77 == 0
        sub = {"endpoint": f"http://127.0.0.1:{h.server_port}/x", "keys": {"p256dh": b64(suya.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)), "auth": b64(secreto)}}
        anotar("ana", sub, ""), anotar("ana", sub, "")
        assert len(camaras.leer(ARCHIVO)) == 1 and mandar("Título", "Texto", "/x") == 1
        assert json.loads(http_ece.decrypt(llego[0][1], private_key=suya, auth_secret=secreto)) == {"titulo": "Título", "texto": "Texto", "ir": "/x", "nivel": "fuerte"} and llego[0][0]["Authorization"].startswith("vapid") and b"Texto" not in llego[0][1]
        otro = anotar("beto", {**sub, "endpoint": sub["endpoint"] + "2"}, "")
        quitar_de("ana")
        assert list(camaras.leer(ARCHIVO)) == [otro]
        codigo[0] = 500
        assert mandar("a", "b") == 0 and camaras.leer(ARCHIVO)
        codigo[0] = 410
        assert mandar("a", "b") == 0 and not camaras.leer(ARCHIVO)
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
