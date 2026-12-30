"""Agrega una cámara al sistema. Se corre en el equipo, con permisos: sudo python3 avisos/agregar.py

Pide dirección, usuario, clave y nombre. Le pregunta a la cámara qué modelo es: si es conocido usa su configuración guardada (ver camaras.py) y si no,
arma una con lo que la cámara informa. Después saca sola la imagen del entorno, y ahí se mide lo que falte y queda guardado para ese modelo."""
import getpass, os, re, subprocess, sys, time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import camaras, dvrip, ronda

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATOS = RAIZ + "/avisos-datos"


def preguntar(url, cuerpo, usuario, clave):
    x = ronda.sobre(cuerpo, usuario, clave)
    with urlopen(Request(url, x, {"Content-Type": "application/soap+xml; charset=utf-8"}), timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def dato(texto, nombre):
    m = re.search(rf"<(?:\w+:)?{nombre}[^>]*>([^<]+)<", texto)
    return m[1].strip() if m else ""


def buscar(host, usuario, clave):
    """(modelo, puerto ONVIF)."""
    fallo = "no responde"
    for puerto in (8899, 80, 8000, 8080, 2020):
        try:
            r = preguntar(f"http://{host}:{puerto}/onvif/device_service", '<GetDeviceInformation xmlns="http://www.onvif.org/ver10/device/wsdl"/>', usuario, clave)
            if dato(r, "Model"):
                return dato(r, "Model"), puerto
        except HTTPError as x:
            fallo = "no aceptó el usuario o la clave" if x.code in (400, 401, 403) else fallo
        except OSError:
            pass
    try:  # las que no hablan ONVIF
        with dvrip.Sesion(host, usuario, clave) as s:
            modelo = s.pedir(1020, {"Name": "SystemInfo"})["SystemInfo"]["DeviceModel"]
    except PermissionError:
        fallo = "no aceptó el usuario o la clave"
    except (OSError, KeyError, ValueError):
        pass
    else:
        if modelo in camaras.modelos(DATOS):
            return modelo, 34567
        raise SystemExit(f"La cámara es del modelo {modelo}, que no habla ONVIF y todavía no se conoce. No se cambió nada.")
    raise SystemExit(f"La cámara {fallo}. No se cambió nada.")


def describir(host, puerto, usuario, clave):
    """Configuración para un modelo desconocido, con lo que informa la cámara."""
    base = f"http://{host}:{puerto}/onvif/"
    r = preguntar(base + "device_service", '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl"><Category>All</Category></GetCapabilities>', usuario, clave)
    rutas = {k: urlsplit(dato(re.search(rf"<(?:\w+:)?{k}>.*?</(?:\w+:)?{k}>", r, re.S)[0], "XAddr")).path for k in ("Media", "PTZ") if re.search(rf"<(?:\w+:)?{k}>", r)}
    media = f"http://{host}:{puerto}{rutas.get('Media', '/onvif/media_service')}"
    perfiles = preguntar(media, '<GetProfiles xmlns="http://www.onvif.org/ver10/media/wsdl"/>', usuario, clave)
    perfil = re.search(r'<(?:\w+:)?Profiles[^>]*token="([^"]+)"', perfiles)[1]
    ancho, alto = (int(dato(perfiles, k) or v) for k, v in (("Width", 1280), ("Height", 720)))
    video = preguntar(media, '<GetStreamUri xmlns="http://www.onvif.org/ver10/media/wsdl"><StreamSetup><Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
                      '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol></Transport></StreamSetup>'
                      f"<ProfileToken>{perfil}</ProfileToken></GetStreamUri>", usuario, clave)
    return modelo_nuevo(dato(video, "Uri").replace("&amp;", "&"), ancho, alto, rutas.get("PTZ", ""), perfil, puerto, usuario, clave)


def modelo_nuevo(video, ancho, alto, ruta, perfil, puerto, usuario, clave):
    u = urlsplit(video)
    camino = u.path + ("?" + u.query if u.query else "")
    if clave and clave in camino:  # algunas ponen el usuario y la clave en la dirección
        camino, ingreso = camino.replace(clave, "{clave}").replace(f"user={usuario}", "user={usuario}"), ""
    else:
        ingreso = "{usuario}:{clave}@"
    dos = alto > ancho  # dos vistas, una arriba de la otra
    return {"video": f"rtsp://{ingreso}{{host}}:{u.port or 554}{camino}", "dos_lentes": dos, "ancho": 1280, "alto": round(1280 * alto / (2 if dos else 1) / ancho / 8) * 8,
            "ruta": ruta, "perfil": perfil, "onvif": puerto}


def en_env(k, v):
    if re.search(r"['\r\n]", v):
        raise SystemExit("La clave o el usuario tienen una comilla simple o un salto de línea: hay que cambiarlos en la cámara. No se cambió nada.")
    return f"{k}='{v}'\n"


def correr(*orden, entra=None):
    return subprocess.run(orden, cwd=RAIZ, input=entra, text=True, capture_output=True, check=True).stdout


def agregar(host, usuario, clave, titulo):
    camaras.DATOS = DATOS
    hay = camaras.leer(DATOS + "/camaras.json")
    modelo, puerto = buscar(host, usuario, clave)
    conocido = modelo in camaras.modelos(DATOS)
    if not conocido:
        propios = camaras.leer(DATOS + "/modelos.json")
        propios[modelo] = describir(host, puerto, usuario, clave)
        camaras.guardar(DATOS + "/modelos.json", propios)
    print(f"Modelo {modelo}: " + ("ya se conoce, uso su configuración guardada." if conocido else "es nuevo. Lo mido solo y queda guardado."))
    k = max([int(n[6:]) for n in hay], default=0) + 1
    n, pre = f"camara{k}", f"FRIGATE_CAM{k}_"
    c = {"titulo": titulo, "modelo": modelo, "puerto": max([x.get("puerto", 0) for x in hay.values()], default=8898) + 1,
         "host": pre + "HOST", "usuario": pre + "USER", "clave": pre + "PASSWORD", "onvif": puerto}
    lineas = en_env(c["host"], host) + en_env(c["usuario"], usuario) + en_env(c["clave"], clave)
    with open(RAIZ + "/.env", "a", encoding="utf-8") as f:
        f.write(lineas)
    camaras.guardar(DATOS + "/camaras.json", {**hay, n: c})
    if camaras.cargar(DATOS)[n]["ruta"]:
        camaras.guardar(f"{DATOS}/ronda/{n}/pedido", time.time())
    correr("docker", "compose", "up", "-d", "--force-recreate")  # toma los datos nuevos de .env; deja de grabar unos segundos
    print(f"Lista: {titulo} ({n}). Ahora saca sola la imagen del entorno; en unos minutos se puede elegir adónde apunta en Cámaras que giran.")


def probar():
    m = modelo_nuevo("rtsp://1.2.3.4:554/user=pepe_password=xyz_channel=1", 2304, 2592, "/onvif/ptz", "000", 80, "pepe", "xyz")
    assert m["video"] == "rtsp://{host}:554/user={usuario}_password={clave}_channel=1" and m["dos_lentes"] and (m["ancho"], m["alto"]) == (1280, 720)
    m = modelo_nuevo("rtsp://1.2.3.4/Streaming/Channels/101?a=1", 2560, 1440, "", "p", 80, "admin", "xyz")
    assert m["video"] == "rtsp://{usuario}:{clave}@{host}:554/Streaming/Channels/101?a=1" and not m["dos_lentes"] and m["alto"] == 720
    assert en_env("A", "x y$z") == "A='x y$z'\n" and dato("<tds:Model>QX 1</tds:Model>", "Model") == "QX 1"
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
    else:
        agregar(input("Dirección IP de la cámara: ").strip(), input("Usuario [admin]: ").strip() or "admin", getpass.getpass("Clave: "), input("Nombre para mostrar: ").strip() or "Cámara nueva")
