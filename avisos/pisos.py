"""Qué es cada parte del piso que ve una cámara: lugar restringido, público o los que se agreguen, cada uno con su color y con cuándo puede haber gente.
Se pinta en /avisos/zonas, sobre una grilla. La usan el motor, para saber dónde pisa alguien, y los avisos.
/datos/pisos.json: {"lugares": [...], "pintado": {vista: la grilla de corrido, cada letra de lugar con cuántas celdas seguidas ocupa; punto, sin pintar}}
Uso: pisos.py probar"""
import json, re, sys
from datetime import datetime
import camaras

ARCHIVO, ANCHO, ALTO, LETRAS = "/datos/pisos.json", 160, 90, "ABCDEFGHIJKL"
COLORES = {"rojo": "#e5261f", "verde": "#1fa83c", "azul": "#2563eb", "amarillo": "#f5c400", "naranja": "#f97316", "violeta": "#8b3fd9", "celeste": "#22b8e6", "rosa": "#ec4899", "marrón": "#8a5a2b", "blanco": "#ffffff"}
REGLAS = {"nunca": "Nunca: avisar a cualquier hora", "siempre": "Siempre: no avisar", "horario": "Solo en este horario"}
DEMORAS = {0: "No avisar", 30: "30 segundos", 60: "1 minuto", 120: "2 minutos", 300: "5 minutos", 600: "10 minutos"}
NIVELES = {"silencioso": "Silencioso: llega sin sonido", "normal": "Normal: suena una vez", "fuerte": "Fuerte: suena y vibra más", "confirmar": "Con confirmación: se repite cada minuto hasta que alguien confirme"}  # de menos a más
VOCES = {"": "No decir nada", "grabado": "«Atención. Este lugar está siendo grabado»", "privado": "«Atención. Es propiedad privada. Está siendo grabado, y ya se dio aviso»"}  # lo que dice el parlante de la cámara: voz-*.ogg
MAS = {"demora": 0, "autos": 0, "conocidos": False, "nivel": "fuerte", "voz": ""}  # segundos que tiene que quedarse alguien, o un auto o una moto, para avisar; y si no avisa por las caras conocidas
EN_MODO = {"avisar": "Avisar siempre", "igual": "Lo mismo que según los horarios", "no": "No avisar nada"}  # lo que hace un lugar con «Estoy en casa» y con «Me voy»
POR_REGLA = {"nunca": {"casa": "avisar", "afuera": "avisar"}, "siempre": {"casa": "igual", "afuera": "igual"}, "horario": {"casa": "no", "afuera": "avisar"}}  # lo que traen de entrada
TODOS = {"dias": [True] * 7, "desde": "08:00", "hasta": "20:00", **MAS}
INICIALES = [{"id": "A", "nombre": "Lugar restringido", "color": "rojo", "regla": "nunca", **TODOS, **POR_REGLA["nunca"]}, {"id": "B", "nombre": "Lugar público", "color": "verde", "regla": "siempre", **TODOS, **POR_REGLA["siempre"]}]


def completar(p):
    """Un lugar guardado antes de que existiera alguna opción."""
    return {**MAS, **POR_REGLA[p["regla"]], **p}


def desplegar(texto):
    return "".join(c * int(n) for c, n in re.findall(r"([.A-L])(\d+)", texto))


def plegar(celdas):
    return "".join(f"{m[1]}{len(m[0])}" for m in re.finditer(r"(.)\1*", celdas))


def leer():
    d = {"lugares": INICIALES, "pintado": {}, **camaras.leer(ARCHIVO)}
    return {"lugares": [completar(p) for p in d["lugares"]], "pintado": {v: desplegar(t) for v, t in d["pintado"].items()}}


def en(pisos, vista, x, y):
    """El lugar pintado en ese punto (de 0 a 1), o None si ahí no hay nada pintado."""
    letra = pisos["pintado"][vista][min(int(y * ALTO), ALTO - 1) * ANCHO + min(int(x * ANCHO), ANCHO - 1)]
    return next((p for p in pisos["lugares"] if p["id"] == letra), None)


def cajas(pisos, vista):
    """[(lugar, izquierda, derecha, arriba, abajo)]: el rectángulo que abarca lo pintado de cada uno."""
    celdas, r = pisos["pintado"].get(vista, ""), []
    for p in pisos["lugares"]:
        if donde := [divmod(k, ANCHO) for k, c in enumerate(celdas) if c == p["id"]]:
            ys, xs = zip(*donde)
            r.append((p, min(xs) / ANCHO, (max(xs) + 1) / ANCHO, min(ys) / ALTO, (max(ys) + 1) / ALTO))
    return r


def revisar(lugares, pintura):
    """Lo que llega de la página, ya limpio: (lugares, celdas), o ValueError con un texto para mostrar."""
    try:
        r = []
        for p in json.loads(lugares):
            horas = [datetime.strptime(p[k], "%H:%M").strftime("%H:%M") for k in ("desde", "hasta")]
            r.append({"id": LETRAS[LETRAS.index(p["id"])] if len(p["id"]) == 1 else None, "nombre": " ".join(str(p["nombre"]).split())[:40], "color": p["color"] if p["color"] in COLORES else "rojo",
                      "regla": p["regla"] if p["regla"] in REGLAS else None, "dias": [bool(d) for d in p["dias"]], "desde": horas[0], "hasta": horas[1],
                      "demora": int(p["demora"]), "autos": int(p["autos"]), "conocidos": bool(p["conocidos"]), "nivel": p["nivel"], "voz": p["voz"], "casa": p["casa"], "afuera": p["afuera"]})
        bien = all(p["id"] and p["regla"] and len(p["dias"]) == 7 and p["demora"] in DEMORAS and p["autos"] in DEMORAS and p["nivel"] in NIVELES and p["voz"] in VOCES and p["casa"] in EN_MODO and p["afuera"] in EN_MODO for p in r) and len({p["id"] for p in r}) == len(r)
        partes = re.findall(r"([.A-L])(\d{1,5})", pintura)
        bien = bien and "".join(map("".join, partes)) == pintura and sum(int(n) for _, n in partes) == ANCHO * ALTO
    except (ValueError, TypeError, KeyError, AttributeError):
        bien = False
    if not bien:
        raise ValueError("Los lugares llegaron mal. Volvé a cargar la página: puede faltar una hora.")
    if not all(p["nombre"] for p in r):
        raise ValueError("Hay un lugar sin nombre.")
    if len({p["nombre"].lower() for p in r}) != len(r):
        raise ValueError("Hay dos lugares con el mismo nombre.")
    for p in r:
        if p["regla"] == "horario" and (p["desde"] == p["hasta"] or not any(p["dias"])):
            raise ValueError(f"{p['nombre']}: elegí al menos un día, y dos horas distintas.")
    return r, desplegar(pintura)


def guardar(vista, lugares, celdas):
    """Los lugares valen para todas las cámaras; lo pintado, para esa. Lo que estaba pintado de un lugar que se quitó queda sin pintar."""
    hay, van = leer()["pintado"], "".join(p["id"] for p in lugares)
    limpias = {v: re.sub(f"[^{van}.]", ".", c) for v, c in {**hay, vista: celdas}.items()}
    camaras.guardar(ARCHIVO, {"lugares": lugares, "pintado": {v: plegar(c) for v, c in limpias.items() if c.strip(".")}})


def probar():
    global ARCHIVO
    import tempfile
    mitad = "".join(("A" if y > x * ALTO / ANCHO else "B") if y > 10 else "." for y in range(ALTO) for x in range(ANCHO))  # un límite inclinado
    assert desplegar(plegar(mitad)) == mitad and len(plegar(mitad)) < 2000
    lugares, celdas = revisar(json.dumps(INICIALES), plegar(mitad))
    assert lugares == INICIALES and celdas == mitad
    patio = {"id": "C", "nombre": " Patio  frontal ", "color": "azul", "regla": "horario", **TODOS, **POR_REGLA["horario"]}
    for malos in ([{**patio, "id": "Z"}], [{**patio, "id": "AB"}], [patio, patio], [{**patio, "regla": "x"}], [{**patio, "dias": [True]}], [{**patio, "demora": 7}], [{**patio, "autos": "x"}], [{**patio, "nivel": "x"}], [{**patio, "nivel": []}], [{**patio, "voz": "../x"}], [{**patio, "casa": "x"}], [{k: v for k, v in patio.items() if k != "afuera"}], [{k: v for k, v in patio.items() if k != "demora"}], [{**patio, "desde": ""}], [{**patio, "nombre": " "}], [{**patio, "hasta": "08:00"}],
                  [{**patio, "dias": [False] * 7}], [patio, {**patio, "id": "D", "nombre": "patio frontal"}], [3], 3):
        try:
            revisar(json.dumps(malos), plegar(mitad))
        except ValueError:
            continue
        raise AssertionError(malos)
    for mala in ("", "A5", "A14399", "A99999", f"Z{ANCHO * ALTO}", "A14400<", "A" * 14400):
        try:
            revisar("[]", mala)
        except ValueError:
            continue
        raise AssertionError(mala)
    with tempfile.TemporaryDirectory() as d:
        ARCHIVO = d + "/p.json"
        assert leer() == {"lugares": INICIALES, "pintado": {}}
        camaras.guardar(ARCHIVO, {"lugares": [{k: v for k, v in INICIALES[0].items() if k not in {**MAS, **POR_REGLA["nunca"]}}]})
        assert leer()["lugares"] == INICIALES[:1]  # guardado antes de que existiera esto
        guardar("c1", INICIALES, mitad)
        guardar("c2", INICIALES, mitad)
        p = leer()
        assert en(p, "c1", .2, .8)["id"] == "A" and en(p, "c1", .8, .3)["id"] == "B" and en(p, "c1", 1, 0) is None and en(p, "c1", 1, 1)
        x, izq, der, _, abajo = cajas(p, "c1")[0]
        assert (x["id"], izq, abajo) == ("A", 0, 1) and .97 < der < 1 and cajas(p, "nada") == []
        guardar("c1", [INICIALES[0]], "." * ANCHO * ALTO)
        p = leer()
        assert list(p["pintado"]) == ["c2"] and set(p["pintado"]["c2"]) == {"A", "."} and en(p, "c2", .8, .3) is None  # se quitó un lugar: se despinta en todas
        guardar("c2", [], p["pintado"]["c2"])
        assert leer() == {"lugares": [], "pintado": {}}
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
