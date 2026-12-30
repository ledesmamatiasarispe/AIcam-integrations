"""Modo casa automático: pasa a «Estoy en casa» cuando el teléfono de alguien está cerca y además una cámara le reconoce la cara, y cambia de modo cuando se fueron todos.
Hacen falta las dos cosas: un teléfono robado, o una cara parecida, no alcanzan para callar los avisos. El teléfono dice solo si está cerca o lejos; dónde queda la casa no sale de él.
/datos/presencia.json: {"activo": bool, "al_salir": modo, "caras": {usuario: carpeta en caras}, "telefonos": {huella de la sesión: {usuario, cerca, desde, salio}}}
Uso: presencia.py probar"""
import sys, threading, time
import camaras

ARCHIVO = "/datos/presencia.json"
AL_SALIR = {"afuera": "Poner «Me voy»: avisa a cualquier hora", "horario": "Volver a los horarios"}
FRESCO, RATO, ESPERA, GRACIA = 1200, 900, 600, 120  # segundos: que vale lo que dijo un teléfono; que vale una cara; que se le da a la cara para reconocerse al llegar; y sin nadie cerca antes de cambiar
candado, oidos, vistas = threading.Lock(), {}, {}  # huella: cuándo habló el teléfono; nombre: cuándo se le vio la cara


def leer():
    return {"activo": False, "al_salir": "afuera", "caras": {}, "telefonos": {}, **camaras.leer(ARCHIVO)}


def anotar(huella, usuario, dice, ahora):
    """dice: «si», «no» o «no se» lo que mandó el teléfono; None si no participa."""
    if dice not in ("si", "no", "no se", None):
        return
    with candado:
        d = leer()
        f = d["telefonos"].get(huella)
        if dice is None:
            if f:
                del d["telefonos"][huella]
                camaras.guardar(ARCHIVO, d)
            return
        cerca = {"si": True, "no": False}.get(dice)
        if cerca is not None:
            oidos[huella] = ahora
        if not f or cerca is not None and f["cerca"] != cerca:
            d["telefonos"][huella] = {"usuario": usuario, "cerca": cerca, "desde": ahora, "salio": ahora if cerca is False else f["salio"] if f else 0}
            camaras.guardar(ARCHIVO, d)


def cambiar(activo, al_salir, caras):
    with candado:
        camaras.guardar(ARCHIVO, {**leer(), "activo": activo, "al_salir": al_salir, "caras": caras})


def olvidar(sesiones):
    """Los teléfonos con la sesión cerrada ya no cuentan."""
    with candado:
        d = leer()
        quedan = {h: f for h, f in d["telefonos"].items() if h in sesiones}
        if quedan != d["telefonos"]:
            camaras.guardar(ARCHIVO, {**d, "telefonos": quedan})


def los_que_cuentan(d):
    return [(h, f, d["caras"][f["usuario"]]) for h, f in d["telefonos"].items() if d["caras"].get(f["usuario"])]


def cerca(c, d, ahora):
    """Los que llegaron después de la última vez que alguien eligió un modo a mano: lo elegido a mano vale hasta que se vayan y vuelvan."""
    return [(f, cara) for h, f, cara in los_que_cuentan(d) if f["cerca"] and ahora - oidos.get(h, 0) < FRESCO and f["desde"] > c.get("modo_manual", 0)]


def decidir(c, d, ahora):
    """(modo, por qué) si hay que cambiarlo, o None. c: la configuración de los avisos."""
    if not d["activo"] or not c["activo"]:
        return None
    es_casa = c.get("modo") == "casa" and c.get("modo_hasta", 0) > ahora
    for f, cara in cerca(c, d, ahora):
        if ahora - vistas.get(cara, 0) < RATO and vistas[cara] > f["salio"]:  # la cara de cuando salía no sirve para volver
            return None if es_casa and c["modo_hasta"] - ahora > 11 * 3600 else ("casa", cara)
    todos = [f for _, f, _ in los_que_cuentan(d)]
    if todos and all(f["cerca"] is False for f in todos) and (ultimo := max(f["desde"] for f in todos)) > c.get("modo_desde", 0) and ahora - ultimo >= GRACIA:
        if d["al_salir"] != c.get("modo", "horario") or c.get("modo_hasta", ahora + 1) <= ahora:
            return d["al_salir"], ""
    return None


def llegando(c, d, ahora):
    """Si alguien acaba de llegar y falta reconocerle la cara: conviene esperar unos segundos antes de avisar."""
    return d["activo"] and any(ahora - f["desde"] < ESPERA for f, _ in cerca(c, d, ahora))


def probar():
    global ARCHIVO
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        ARCHIVO, c, x = t + "/p.json", {"activo": True}, 1e6
        va = lambda ahora, **k: decidir({**c, **k}, leer(), ahora)
        cambiar(True, "afuera", {"ana": "Ana", "beto": "Beto", "caro": ""})
        anotar("a", "ana", "si", x)
        vistas["Beto"] = x + 5
        assert va(x + 5) is None and llegando(c, leer(), x + 5)  # la cara es de otra persona
        vistas["Ana"] = x + 10
        assert va(x + 10) == ("casa", "Ana") and va(x + 10, activo=False) is None and va(x + 10, modo_manual=x + 1) is None
        assert va(x + 10, modo="casa", modo_hasta=x + 12 * 3600) is None and va(x + 10, modo="casa", modo_hasta=x + 3600) == ("casa", "Ana") == va(x + 10, modo="casa", modo_hasta=x)
        assert va(x + 10 + RATO) is None and va(x + 10 + FRESCO) is None
        casa = {"modo": "casa", "modo_hasta": x + 9e4, "modo_desde": x + 10}
        vistas["Ana"] = x + 95  # la cámara la ve salir
        anotar("a", "ana", "no", x + 100)
        assert va(x + 150, **casa) is None and va(x + 230, **casa) == ("afuera", "") and va(x + 230, **{**casa, "modo_desde": x + 200}) is None
        anotar("a", "ana", "si", x + 240)
        assert va(x + 245) is None  # el teléfono volvió, pero la cara es la de cuando salía
        vistas["Ana"] = x + 250
        assert va(x + 250) == ("casa", "Ana") and va(x + 250, modo="afuera", modo_manual=x + 241) is None  # lo eligió a mano y todavía no se fue
        anotar("b", "beto", "si", x + 260)
        anotar("a", "ana", "no", x + 300)
        assert va(x + 900, **casa) is None  # queda uno
        anotar("b", "beto", "no se", x + 900)
        assert leer()["telefonos"]["b"]["cerca"] is True
        anotar("c", "caro", "si", x + 900)  # tiene el teléfono, pero nadie le dio una cara: no cuenta
        anotar("b", "beto", "no", x + 1000)
        assert va(x + 1200, **casa) == ("afuera", "")
        cambiar(True, "horario", leer()["caras"])
        assert va(x + 1200, **casa) == ("horario", "") and va(x + 1200) is None
        anotar("b", "beto", None, x + 1200)
        olvidar({"a"})
        assert list(leer()["telefonos"]) == ["a"]
        anotar("z", "ana", "no se", x)
        assert leer()["telefonos"]["z"]["cerca"] is None and va(x + 1300, **casa) is None  # de ese no se sabe
        anotar("z", "ana", "cualquiera", x)
        cambiar(False, "afuera", leer()["caras"])
        assert va(x + 1300) is None
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
