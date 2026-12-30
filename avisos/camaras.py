"""Qué cámaras hay y cómo es cada modelo, para no configurar a mano las que se agreguen.

modelos.json (en el repositorio): lo que vale para cualquier cámara de ese modelo. /datos/modelos.json: lo mismo, de los modelos que este equipo midió solo.
/datos/camaras.json: las de este equipo, con su modelo; las direcciones y las claves están en .env y acá va solo el nombre de cada dato.
/datos/ronda/camaraN/medidas.json: lo que cambia en una cámara en particular, como la velocidad. Lo agrega agregar.py y lo mide ronda.py."""
import json, os

DATOS = "/datos"
# ancho y alto: medidas de detección. vel y velv: puntos por segundo de giro, a los costados y en altura. base: segundos que tarda en arrancar menos los
# que tarda en frenar. demora: segundos de atraso del video. puntos: si guarda posiciones. reves: gira al revés. lente: f, k1 y k2 medidos (ver
# panorama.py) y cuánto confiar en ellos, o None si hay que medirlo. giro: radianes de tope a tope. dos_lentes: manda dos vistas apiladas, la fija arriba.
# sonido y avisa: en falso, esa cámara se graba muda y no manda avisos al teléfono. tope_gb: lo máximo que ocupan sus grabaciones; 0, sin tope propio.
# video_fija: por dónde manda la vista fija, si no viene apilada con la otra. dvrip: no habla ONVIF y se mueve por otro camino (ver dvrip.py).
# telefono: es un teléfono con la aplicación, que manda él su video: no tiene dirección, clave ni puerto.
# habla: por dónde se le manda la voz al parlante, [códec, dirección], o None si no tiene parlante.
GENERAL = dict(ancho=1280, alto=720, ruta="/onvif/ptz_service", perfil="", onvif=8899, demora=4, base=0, vel=300, velv=300, puntos=False, reves=False,
               dos_lentes=False, video_fija="", dvrip=False, sonido=True, avisa=True, tope_gb=0, telefono=False, habla=None, lente=None, entrada="-rtsp_transport tcp -timeout 10000000 -analyzeduration 15000000 -probesize 20000000")


def leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def guardar(ruta, datos):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta + ".tmp", "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    os.replace(ruta + ".tmp", ruta)


def modelos(datos=None):
    return {**leer(os.path.dirname(os.path.abspath(__file__)) + "/modelos.json"), **leer((datos or DATOS) + "/modelos.json")}


def cargar(datos=None):
    """{nombre: todo lo que se sabe de esa cámara}. Lo de cada una pesa más que lo de su modelo, y lo del modelo más que lo general."""
    datos, todos, r = datos or DATOS, modelos(datos), {}
    for n, c in leer(datos + "/camaras.json").items():
        d = {**GENERAL, **todos.get(c["modelo"], {}), **c, **leer(f"{datos}/ronda/{n}/medidas.json")}
        d["url"] = f"http://puente:{d.get('puerto')}{d['ruta']}"
        if d["dos_lentes"]:
            d["fija"] = n + "_fija"
        r[n] = d
    return r


def aprender(modelo, medidas, datos=None):
    """Guarda lo medido como configuración general de ese modelo, si todavía no lo tenía."""
    ruta = (datos or DATOS) + "/modelos.json"
    propios, sabe = leer(ruta), modelos(datos).get(modelo, {})
    nuevas = {k: v for k, v in medidas.items() if sabe.get(k) is None}
    if nuevas:
        propios[modelo] = {**sabe, **propios.get(modelo, {}), **nuevas}
        guardar(ruta, propios)
    return nuevas


def probar():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        assert cargar(d) == {}
        guardar(d + "/camaras.json", {"camara1": {"titulo": "A", "modelo": "JA-A12", "puerto": 8899}, "camara2": {"titulo": "B", "modelo": "XM535_X6E-WEQ_8M", "puerto": 8900},
                                      "camara3": {"titulo": "C", "modelo": "raro", "puerto": 8901}})
        guardar(d + "/ronda/camara1/medidas.json", {"vel": 5})
        c = cargar(d)
        assert c["camara1"]["vel"] == 5 and c["camara1"]["velv"] == 880 and c["camara1"]["url"] == "http://puente:8899/onvif/Ptz" and "fija" not in c["camara1"]
        assert c["camara2"]["fija"] == "camara2_fija" and c["camara2"]["giro"] == 4.75 and c["camara3"]["lente"] is None
        assert aprender("raro", {"vel": 100, "lente": [900, 0, 0, 30]}, d) and cargar(d)["camara3"]["vel"] == 100
        assert not aprender("raro", {"vel": 200}, d) and not aprender("JA-A12", {"vel": 1}, d) and cargar(d)["camara3"]["vel"] == 100
        guardar(d + "/camaras.json", {"camara5": {"titulo": "Teléfono", "modelo": "telefono"}})
        c = cargar(d)["camara5"]
        assert c["telefono"] and not c["ruta"] and not c["video"] and c["sonido"] and c["avisa"]
    print("pruebas bien")


if __name__ == "__main__":
    probar()
