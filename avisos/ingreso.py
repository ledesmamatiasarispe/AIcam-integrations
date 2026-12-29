"""Ingreso a la página: usuarios, sesiones y freno a quien prueba claves. Es la única barrera hacia internet: no aflojar.
Uso, dentro del contenedor avisos: ingreso.py clave USUARIO (crea el usuario o le cambia la clave, y muestra la nueva) | ingreso.py probar"""
import base64, hashlib, hmac, json, os, re, secrets, sys, threading, time

DATOS = "/datos/ingreso"
DIAS = 30  # lo que dura una sesión sin usarse
FRENO = ((60, 5), (3600, 20))  # (segundos, intentos fallados que se permiten desde una misma dirección)
FRENO_TODOS = 3600, 200  # entre todas las direcciones juntas
candado, fallas = threading.RLock(), {}
PERMISOS = {"mirar": "Solo mirar", "todo": "Todo"}  # van en permisos.json, aparte de las claves
LETRAS = "abcdefghjkmnpqrstuvwxyz23456789"  # sin las que se confunden al dictarlas


def leer(nombre):
    try:
        with open(f"{DATOS}/{nombre}.json", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def guardar(nombre, datos):
    os.makedirs(DATOS, mode=0o700, exist_ok=True)
    ruta = f"{DATOS}/{nombre}.json"
    with open(os.open(ruta + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(datos, f)
    os.replace(ruta + ".tmp", ruta)


def cifrar(clave):
    sal = secrets.token_bytes(16)
    return "scrypt$" + sal.hex() + "$" + hashlib.scrypt(clave.encode(), salt=sal, n=2 ** 15, r=8, p=1, maxmem=2 ** 26).hex()


def coincide(clave, guardada):
    tipo, *p = guardada.split("$")
    if tipo == "scrypt":
        return hmac.compare_digest(hashlib.scrypt(clave.encode(), salt=bytes.fromhex(p[0]), n=2 ** 15, r=8, p=1, maxmem=2 ** 26).hex(), p[1])
    if tipo == "pbkdf2_sha256":  # las que se trajeron de Frigate
        return hmac.compare_digest(base64.b64encode(hashlib.pbkdf2_hmac("sha256", clave.encode(), p[1].encode(), int(p[0]))).decode(), p[2])
    return False


NADIE = cifrar(secrets.token_hex(16))  # para tardar lo mismo aunque el usuario no exista


def frenado(quien, ahora):
    with candado:
        for k in [k for k, v in fallas.items() if ahora - v[-1] > 3600]:
            del fallas[k]
        mias = fallas.get(quien, [])
        return any(sum(ahora - t < rato for t in mias) >= tope for rato, tope in FRENO) or sum(ahora - t < FRENO_TODOS[0] for v in fallas.values() for t in v) >= FRENO_TODOS[1]


def entrar(usuario, clave, quien):
    """La sesión nueva, None si está mal, o False si probó demasiadas veces."""
    ahora = time.time()
    if frenado(quien, ahora):
        return False
    with candado:
        fallas.setdefault(quien, []).append(ahora)  # se anota antes de mirar: muchos intentos a la vez también cuentan
    guardada = leer("usuarios").get(usuario)
    bien = coincide(clave[:200], guardada or NADIE)
    if not guardada or not bien:
        return None
    with candado:
        if leer("usuarios").get(usuario) != guardada:  # mientras se revisaba la quitaron o le cambiaron la clave
            return None
        fallas.pop(quien, None)
        sesion, todas = secrets.token_urlsafe(32), {k: v for k, v in leer("sesiones").items() if v["vence"] > ahora}
        todas[huella(sesion)] = {"usuario": usuario, "vence": ahora + DIAS * 86400}
        guardar("sesiones", todas)
    return sesion


def huella(sesion):
    return hashlib.sha256(sesion.encode()).hexdigest()


def quien_es(sesion):
    """El usuario de esa sesión, o None."""
    if not sesion:
        return None
    with candado:
        ahora, todas = time.time(), leer("sesiones")
        s = todas.get(huella(sesion))
        if not s or s["vence"] < ahora or s["usuario"] not in leer("usuarios"):
            return None
        if s["vence"] - ahora < (DIAS - 1) * 86400:  # una vez por día la estira
            s["vence"] = ahora + DIAS * 86400
            guardar("sesiones", todas)
        return s["usuario"]


def salir(sesion=None, usuario=None, menos=None):
    """Cierra esa sesión, o todas las del usuario menos una."""
    with candado:
        guardar("sesiones", {k: v for k, v in leer("sesiones").items() if k != (sesion and huella(sesion)) and (v["usuario"] != usuario or k == (menos and huella(menos)))})


def cambiar(usuario, clave, sesion=None):
    """sesion: la de quien cambia su propia clave. Si se la cerraron recién, no cambia nada: podría volver a crear a alguien que ya quitaron."""
    if len(clave) < 10:
        raise ValueError("La clave nueva tiene que tener 10 letras o más.")
    if len(clave) > 200:
        raise ValueError("La clave nueva es demasiado larga.")
    with candado:
        if sesion is not None and quien_es(sesion) != usuario:
            raise ValueError("Se cerró tu sesión. Volvé a ingresar.")
        guardar("usuarios", {**leer("usuarios"), usuario: cifrar(clave)})


def permiso_de(usuario):
    """«todo» o «mirar». Quien está y no figura es de antes de que hubiera permisos: el dueño. Ante cualquier duda, «mirar»."""
    with candado:
        return "todo" if usuario in leer("usuarios") and leer("permisos").get(usuario, "todo") == "todo" else "mirar"


def personas():
    with candado:
        return {u: permiso_de(u) for u in sorted(leer("usuarios"), key=str.lower)}


def administrar(quien, accion, usuario, permiso=""):
    """Lo que alguien con «todo» hace con otra persona. Devuelve su clave nueva, si corresponde.
    Todo bajo el candado, y nadie se toca a sí mismo: así siempre queda al menos uno con «todo», aunque dos se quiten a la vez."""
    with candado:
        hay = personas()
        if hay.get(quien) != "todo":
            raise ValueError("Ya no tenés permiso para cambiar personas.")
        if accion not in ("agregar", "permiso", "clave", "quitar") or accion in ("agregar", "permiso") and permiso not in PERMISOS:
            raise ValueError("Falta elegir qué hacer.")
        if accion == "agregar":
            if not re.fullmatch(r"[A-Za-z0-9.-]{1,30}", usuario):
                raise ValueError("El nombre puede tener letras sin tilde, números, punto y guion, hasta 30, sin espacios.")
            if usuario.lower() in map(str.lower, hay):
                raise ValueError("Ya hay alguien con ese nombre.")
        elif usuario not in hay:
            raise ValueError("Esa persona ya no está.")
        elif usuario == quien:
            raise ValueError("A vos mismo no te podés cambiar acá: tiene que hacerlo otra persona con permiso para todo.")
        salir(usuario=usuario)
        if accion == "quitar":  # el permiso, después: sin él valdría «todo»
            guardar("usuarios", {k: v for k, v in leer("usuarios").items() if k != usuario})
            guardar("permisos", {k: v for k, v in leer("permisos").items() if k != usuario})
        if accion in ("agregar", "permiso"):  # el permiso, antes que el usuario: por lo mismo
            guardar("permisos", {**leer("permisos"), usuario: permiso})
        if accion in ("agregar", "clave"):
            nueva = "-".join("".join(secrets.choice(LETRAS) for _ in range(4)) for _ in range(4))
            cambiar(usuario, nueva)
            return nueva


def de_consola(usuario):
    """La salida de emergencia del dueño: crea con «todo». A quien ya está le deja el permiso que tenía, salvo que no quede nadie con «todo»."""
    nueva = secrets.token_urlsafe(15)
    if usuario not in leer("usuarios") or "todo" not in personas().values():
        guardar("permisos", {**leer("permisos"), usuario: "todo"})
    cambiar(usuario, nueva)
    salir(usuario=usuario)
    return nueva


def adonde(ruta):
    """Después de ingresar solo se vuelve a una página propia."""
    return ruta if re.fullmatch(r"/(?![/\\])[\w/.?=&%:+-]*", ruta or "") else "/"


def probar():
    global DATOS
    import tempfile
    with tempfile.TemporaryDirectory() as DATOS:
        cambiar("ana", "una clave larga")
        assert entrar("ana", "otra", "1") is None and entrar("nadie", "una clave larga", "1") is None
        s = entrar("ana", "una clave larga", "1")
        assert quien_es(s) == "ana" and not quien_es(s + "x") and not quien_es("") and s not in open(DATOS + "/sesiones.json").read()
        otra = entrar("ana", "una clave larga", "1")
        salir(usuario="ana", menos=otra)
        assert not quien_es(s) and quien_es(otra)
        salir(otra)
        assert not quien_es(otra)
        assert [entrar("ana", "x", "2") for _ in range(6)] == [None] * 5 + [False] and entrar("ana", "una clave larga", "2") is False and entrar("ana", "una clave larga", "3")
        assert oct(os.stat(DATOS + "/usuarios.json").st_mode)[-3:] == "600"
        h = "pbkdf2_sha256$1000$sal$" + base64.b64encode(hashlib.pbkdf2_hmac("sha256", b"hola", b"sal", 1000)).decode()
        assert coincide("hola", h) and not coincide("chau", h) and not coincide("x", "raro$1")
        todas = leer("sesiones")
        guardar("sesiones", {k: {**v, "vence": 1} for k, v in todas.items()})
        assert not quien_es(entrar("ana", "una clave larga", "3") + "x") and len(leer("sesiones")) == 1  # las vencidas se van
        for corta in ("corta", "x" * 201):
            try:
                cambiar("ana", corta)
            except ValueError:
                continue
            raise AssertionError(corta)
        assert personas() == {"ana": "todo"} and permiso_de("nadie") == "mirar"  # la dueña no figura en permisos.json
        s = entrar("ana", "una clave larga", "3")
        clave = administrar("ana", "agregar", "beto", "mirar")
        assert personas() == {"ana": "todo", "beto": "mirar"} and re.fullmatch(r"[a-z2-9]{4}(-[a-z2-9]{4}){3}", clave) and clave not in "".join(open(f"{DATOS}/{n}").read() for n in os.listdir(DATOS))
        b = entrar("beto", clave, "4")

        def falla(*a):
            antes = {n: leer(n) for n in ("usuarios", "permisos", "sesiones")}
            try:
                administrar(*a)
            except ValueError:
                assert antes == {n: leer(n) for n in antes}, a
                return
            raise AssertionError(a)
        for malo in ("beto", "BETO", "", "a b", "a/b", "ñandú", "x" * 31, "x\n", "<b>"):
            falla("ana", "agregar", malo, "mirar")
        for a in (("agregar", "caro", ""), ("agregar", "caro", "jefe"), ("permiso", "beto", "x"), ("x", "beto"), ("quitar", "caro"), ("clave", "caro"), ("quitar", "ana"), ("clave", "ana"), ("permiso", "ana", "mirar")):
            falla("ana", *a)
        falla("beto", "agregar", "caro", "todo"), falla("beto", "permiso", "beto", "todo"), falla("nadie", "quitar", "beto")
        assert quien_es(b) == "beto" and administrar("ana", "permiso", "beto", "todo") is None and not quien_es(b) and permiso_de("beto") == "todo"
        b = entrar("beto", clave, "4")
        nueva = administrar("ana", "clave", "beto")
        assert nueva != clave and not quien_es(b) and permiso_de("beto") == "todo" and entrar("beto", clave, "5") is None
        b = entrar("beto", nueva, "4")
        juntos = [threading.Thread(target=lambda a, q: (barrera.wait(), [administrar(a, "quitar", q)]), args=x) for x in (("ana", "beto"), ("beto", "ana"))]
        antes, barrera, threading.excepthook = threading.excepthook, threading.Barrier(2), lambda a: None  # a uno de los dos le falla: es lo que se prueba
        [h.start() for h in juntos], [h.join() for h in juntos]
        threading.excepthook = antes
        assert list(personas().values()) == ["todo"]
        guardar("usuarios", {"ana": cifrar("una clave larga")}), guardar("permisos", {})
        clave = administrar("ana", "agregar", "beto", "mirar")
        b = entrar("beto", clave, "4")
        administrar("ana", "quitar", "beto")
        try:
            cambiar("beto", "otra clave larga", b)
            raise AssertionError("volvió")
        except ValueError:
            pass
        assert not quien_es(b) and personas() == {"ana": "todo"} and leer("permisos") == {} and quien_es(entrar("ana", "una clave larga", "3")) == "ana"
        clave, mira = administrar("ana", "agregar", "beto", "mirar"), coincide
        globals()["coincide"] = lambda *a: mira(*a) and (administrar("ana", "quitar", "beto"), True)[1]  # la quitan mientras ingresa
        assert entrar("beto", clave, "7") is None and not leer("permisos")
        globals()["coincide"] = mira
        real, orden = globals()["guardar"], []
        globals()["guardar"] = lambda n, d: (orden.append(n), real(n, d))
        administrar("ana", "agregar", "beto", "mirar"), administrar("ana", "quitar", "beto")
        globals()["guardar"] = real
        assert orden == ["sesiones", "permisos", "usuarios", "sesiones", "usuarios", "permisos"]
        guardar("permisos", {"beto": "mirar"})
        assert entrar("beto", de_consola("beto"), "6") and permiso_de("beto") == "todo"
        administrar("ana", "permiso", "beto", "mirar"), de_consola("beto")
        assert permiso_de("beto") == "mirar" and quien_es(entrar("beto", de_consola("beto"), "6"))
        for raro in ("jefe", None, ["todo"], 1, "TODO"):
            guardar("permisos", {"beto": raro})
            assert permiso_de("beto") == "mirar"
        guardar("permisos", {"ana": "mirar", "beto": "mirar"}), de_consola("ana")
        assert personas() == {"ana": "todo", "beto": "mirar"}
    assert adonde("/historial?dia=2026-12-29") == "/historial?dia=2026-12-29"
    assert [adonde(x) for x in ("//malo.com", "https://malo.com", "/\\malo.com", "", None, "/a\r\nb")] == ["/"] * 6
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
    elif sys.argv[1:2] == ["clave"] and len(sys.argv) == 3:
        print(de_consola(sys.argv[2]))
