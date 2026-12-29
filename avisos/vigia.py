"""Vigila el sistema de cámaras desde OTRA computadora, en otra red: avisa si deja de dar señales y cuando vuelve.
Uso: vigia.py | vigia.py probar
Se instala con vigia.sh. No necesita nada de este repositorio más que este archivo.
En ~/.config/aicam-vigia.json: {"direccion": "https://…", "canal": "…"}. El canal es una clave: no sale de ese archivo."""
import json, os, subprocess, sys, time
from datetime import datetime
from urllib.request import Request, urlopen

CONFIG, ANOTADO = os.path.expanduser("~/.config/aicam-vigia.json"), os.path.expanduser("~/.local/state/aicam-vigia.json")
NTFY = os.environ.get("NTFY_URL", "https://ntfy.sh")
CADA, CALLADO, VUELTA = 60, 300, 120  # segundos entre miradas; sin señales, y con señales de nuevo, para avisar


def contesta(direccion):
    try:
        with urlopen(direccion + "/login", timeout=20) as r:
            return b"AIcam" in r.read(20000)
    except (OSError, ValueError):
        return False


def hay_red():
    """Si esta computadora tiene internet y Tailscale. Sin eso no se sabe nada de la otra, y no hay que acusarla."""
    try:
        urlopen(NTFY + "/v1/health", timeout=15).close()
        return json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=15).stdout)["Self"]["Online"]
    except FileNotFoundError:  # sin Tailscale en esta computadora: se llega por internet
        return True
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return False


def lapso(segundos):
    h, m = divmod(max(round(segundos / 60), 1), 60)
    return " y ".join(f"{n} {t}{'s' * (n != 1)}" for n, t in ((h, "hora"), (m, "minuto")) if n)


def hora(t, ahora):
    return f"{datetime.fromtimestamp(t):{'las %H:%M' if ahora - t < 43200 else 'el %d/%m a las %H:%M'}}"


def mirar(s, anda, ahora):
    """s: lo anotado. anda: True, False, o None si no se pudo saber. Devuelve el aviso que corresponde, o None.
    visto: la última señal; mal y bien: desde cuándo está así, sin huecos; avisado: si ya se avisó que está callado."""
    if anda is None or ahora - s.get("hora", ahora) > 5 * CADA:  # no se pudo mirar, o esta computadora estuvo apagada: se empieza a contar de nuevo
        s["mal"] = s["bien"] = None
    s["hora"] = ahora
    if anda is None:
        return None
    if anda:
        s["mal"], s["bien"] = None, s.get("bien") or ahora
        if not s.get("avisado"):
            s["visto"] = ahora
        elif ahora - s["bien"] >= VUELTA:
            return "Volvieron las cámaras", f"El sistema da señales de nuevo desde {hora(s['bien'], ahora)}. Estuvo callado {lapso(s['bien'] - s['visto'])}."
    else:
        s["bien"], s["mal"] = None, s.get("mal") or ahora
        if s.get("visto") and not s.get("avisado") and ahora - s["mal"] >= CALLADO:
            return "Las cámaras no dan señales", f"No contestan desde {hora(s['visto'], ahora)}. Puede ser la luz, internet o la computadora de las cámaras. Mientras tanto, no hay avisos de personas."
    return None


def mandar(c, titulo, texto):
    urlopen(Request(NTFY, json.dumps({"topic": c["canal"], "title": titulo, "message": texto, "priority": 5, "click": c["direccion"]}).encode(), {"Content-Type": "application/json"}), timeout=20).close()


def anotar(s):
    os.makedirs(os.path.dirname(ANOTADO), exist_ok=True)
    with open(ANOTADO + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(ANOTADO + ".tmp", ANOTADO)


def vuelta(c, s, ahora):
    anda = contesta(c["direccion"]) or (False if hay_red() else None)
    if aviso := mirar(s, anda, ahora):
        mandar(c, *aviso)  # si falla no queda como avisado, y se reintenta en la próxima
        s["avisado"] = not anda
        if anda:
            s["visto"] = ahora
        print(*aviso, flush=True)
    anotar(s)


def vigilar():
    with open(CONFIG) as f:
        c = json.load(f)
    try:
        with open(ANOTADO) as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    while True:
        try:
            vuelta(c, s, time.time())
        except Exception as x:
            print("error:", type(x).__name__, x, file=sys.stderr, flush=True)
        time.sleep(CADA)


def probar():
    d, s, dio, fallar = datetime(2026, 12, 29, 3, 10).timestamp(), {}, [], [False]

    def mandar_(c, *a):
        if fallar[0]:
            raise OSError("sin red")
        dio.append(a)

    como = [True]
    globals().update(contesta=lambda _: como[0] is True, hay_red=lambda: como[0] is not None, mandar=mandar_, anotar=lambda s: None)

    def pasan(minutos, estado):
        nonlocal d
        como[0] = estado
        dio.clear()
        for _ in range(minutos):
            d += 60
            try:
                vuelta({"direccion": "x"}, s, d)
            except OSError:
                pass
        return list(dio)

    assert pasan(3, False) == [] and pasan(9, False) == []  # nunca se la vio andar: falta terminar de instalar
    assert pasan(5, True) == pasan(4, False) == pasan(1, True) == []  # un corte corto no avisa
    a = pasan(20, False)
    assert len(a) == 1 and "desde las 03:32" in a[0][1], a
    assert pasan(1, True) == pasan(3, False) == []  # va y viene: sigue siendo el mismo corte
    a = pasan(5, True)
    assert len(a) == 1 and "Estuvo callado 25 minutos" in a[0][1], a
    assert pasan(60, None) == pasan(4, False) == pasan(1, True) == []  # sin red acá, no se acusa a la otra
    fallar[0] = True
    assert pasan(8, False) == []
    fallar[0] = False
    assert len(pasan(1, False)) == 1 and pasan(5, False) == []  # no pudo avisar: insiste hasta que sale, una vez
    pasan(5, True)
    d += 9 * 3600  # esta computadora estuvo apagada
    assert pasan(5, False) == [] and len(pasan(1, False)) == 1
    print("pruebas bien")


if __name__ == "__main__":
    probar() if sys.argv[1:] == ["probar"] else vigilar()
