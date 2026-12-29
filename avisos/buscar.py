"""Buscar escribiendo: ordena las detecciones por lo que se parecen a una frase en castellano, y avisa si aparece algo que se está buscando.
Uso: buscar.py | buscar.py probar
Usa SigLIP 2, que entiende castellano. De cada detección guarda 768 números; los modelos se cargan al usarlos y se sueltan enseguida, porque la memoria es poca.
Medido el 2026-12-29 con 270 fotos: el modelo de imágenes tiene que ser el completo (el comprimido no encontraba los gatos); el de texto puede ser el comprimido.
Comparar una foto con otra no sirve para avisar: pesa más el fondo que la persona o el auto."""
import json, os, sqlite3, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
import oido, opinion

DONDE, CARPETA, BUSCADOS = "http://buscar:5000", "/datos/buscar", "/datos/buscados.json"  # {id: {texto, minimo}}: lo escribe la página
ORIGEN = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/dedd1e35000301332db9d8d769b3c0f9d5af72ad/"
ARCHIVOS = {"vision.onnx": ("onnx/vision_model.onnx", "c0573e3f4140c3a7c4e9cc5912bd6b26a033b46a6a8e8af26cbea262b163bcad"),
            "texto.onnx": ("onnx/text_model_quantized.onnx", "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"),
            "tokenizer.json": ("tokenizer.json", "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322")}
# Desde qué parecido se avisa. Medido el 2026-12-29: con .108 no hubo ningún error en «auto rojo», «persona con auriculares» y «persona mirando el celular», pero se
# escapa parte de lo que hay; con .095 aparecen más y también algún error («persona con remera roja» dio .10 con otras ropas).
# Para mostrar en la búsqueda alcanza con menos. De 30 cosas que no estaban, con .085 quedan afuera 25 (martillo .077, taladro .084); un gato que sí estaba dio .089.
MUESTRA = .085
MINIMOS = {"seguro": .108, "sensible": .095}


def preguntar(ruta, espera=40, **q):
    with urlopen(f"{DONDE}/{ruta}?" + urlencode(q), timeout=espera) as r:
        return json.load(r)


class Prestado:
    """Un modelo que ocupa memoria solo mientras se usa. Nunca hay dos a la vez: juntos ocupan más de 1 GB."""
    candado, puesto = threading.RLock(), None

    def __init__(s, cargar):
        s.cargar, s.modelo, s.usado = cargar, None, 0

    def __call__(s, x):
        with s.candado:
            if Prestado.puesto is not s:
                Prestado.soltar()
                s.modelo, Prestado.puesto = s.cargar(), s
            s.usado = time.time()
            return s.modelo(x)

    @classmethod
    def soltar(cls, ahora=float("inf")):
        with cls.candado:
            if cls.puesto and ahora - cls.puesto.usado > 30:
                cls.puesto.modelo = cls.puesto = None
                import ctypes, gc
                gc.collect()
                ctypes.CDLL("libc.so.6").malloc_trim(0)


def sesion(nombre):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.intra_op_num_threads, o.log_severity_level, o.enable_cpu_mem_arena = 3, 3, False
    return ort.InferenceSession(f"{CARPETA}/{nombre}", o, providers=["CPUExecutionProvider"])


def uno(v):
    import numpy as np
    return (v / np.linalg.norm(v)).astype(np.float32)


def cargar_vision():
    import cv2, numpy as np
    s = sesion("vision.onnx")

    def mirar(jpg):
        x = cv2.cvtColor(cv2.resize(cv2.imdecode(np.frombuffer(jpg, np.uint8), 1), (224, 224), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        return uno(s.run(["pooler_output"], {"pixel_values": (x.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None]})[0][0])

    return mirar


def cargar_texto():
    import numpy as np
    from tokenizers import Tokenizer
    s, palabras = sesion("texto.onnx"), Tokenizer.from_file(CARPETA + "/tokenizer.json")

    def leer(t):
        i = palabras.encode(t.lower()).ids[:64]
        return uno(s.run(["pooler_output"], {"input_ids": np.array([i + [0] * (64 - len(i))], np.int64)})[0][0])

    return leer


class Indice:
    def __init__(s, ruta, vision, texto):
        s.vision, s.texto, s.candado = vision, texto, threading.Lock()
        s.db = sqlite3.connect(ruta, check_same_thread=False)
        s.db.execute("CREATE TABLE IF NOT EXISTS fotos(id TEXT PRIMARY KEY, v BLOB)")
        s.db.execute("CREATE TABLE IF NOT EXISTS textos(texto TEXT PRIMARY KEY, v BLOB)")
        s.vistos, s.coincidencias = {}, []  # huella del último recorte de cada una; [(hora, qué se buscaba, detección)]

    def hacer(s, orden, *datos):
        with s.candado, s.db:
            return s.db.execute(orden, datos).fetchall()

    def frase(s, t):
        import numpy as np
        t = " ".join(t.lower().split())[:100]
        hay = s.hacer("SELECT v FROM textos WHERE texto = ?", t)
        if hay:
            return np.frombuffer(hay[0][0], np.float32)
        v = s.texto(t)
        s.hacer("DELETE FROM textos WHERE rowid NOT IN (SELECT rowid FROM textos ORDER BY rowid DESC LIMIT 200)")
        s.hacer("INSERT OR REPLACE INTO textos VALUES(?,?)", t, v.tobytes())
        return v

    def buscar(s, t, cuantas=100):
        """[(detección, parecido)], primero lo más parecido."""
        import numpy as np
        filas = s.hacer("SELECT id, v FROM fotos")
        if not filas or not t.strip():
            return []
        p = np.frombuffer(b"".join(v for _, v in filas), np.float32).reshape(len(filas), -1) @ s.frase(t)
        return [(filas[i][0], round(float(p[i]), 4)) for i in np.argsort(-p)[:cuantas]]

    def sumar(s, e, pedir, buscados=None, ahora=0):
        """Guarda los números de una detección, si su foto cambió, y la compara con lo que se está buscando."""
        try:
            foto = pedir(f"/events/{e['id']}/thumbnail.jpg")
        except HTTPError:
            return
        if s.vistos.get(e["id"]) == hash(foto):
            return
        v = s.vision(foto)
        s.vistos[e["id"]] = hash(foto)
        s.hacer("INSERT OR REPLACE INTO fotos VALUES(?,?)", e["id"], v.tobytes())
        for i, b in (buscados or {}).items():
            if float(s.frase(b["texto"]) @ v) >= b["minimo"] and not any(c[1:] == (i, e["id"]) for c in s.coincidencias):
                s.coincidencias.append((ahora, i, e["id"]))

    def repasar(s, pedir):
        """Suma lo que falte de todo el historial y saca lo que ya se borró."""
        hay, hasta = set(), None
        saben = {i for i, in s.hacer("SELECT id FROM fotos")}
        while lista := [e for e in json.loads(pedir("/events?" + urlencode({"limit": 500, **({"before": hasta} if hasta else {})})))]:
            hasta = lista[-1]["start_time"]
            for e in lista:
                if e["label"] not in oido.SONIDOS:
                    hay.add(e["id"])
                    if e["id"] not in saben:
                        s.sumar(e, pedir)
        for i in saben - hay:
            s.hacer("DELETE FROM fotos WHERE id = ?", i)
            s.vistos.pop(i, None)


def leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def vigilar(indice):
    repaso = 0
    while True:
        try:
            ahora = time.time()
            nuevas = json.loads(opinion.pedir("/events?limit=50&in_progress=1")) + json.loads(opinion.pedir(f"/events?limit=50&after={ahora - 120}"))
            for e in {e["id"]: e for e in nuevas if e["label"] not in oido.SONIDOS}.values():
                indice.sumar(e, opinion.pedir, leer(BUSCADOS), ahora)
            indice.coincidencias = [c for c in indice.coincidencias if ahora - c[0] < 3600]
            if ahora - repaso > 1800:
                repaso = ahora
                indice.repasar(opinion.pedir)
            Prestado.soltar(time.time())
        except Exception as x:
            print("buscar:", type(x).__name__, x, flush=True)
            time.sleep(20)
        time.sleep(3)


def probar():
    import tempfile
    import numpy as np
    eje = lambda k: np.eye(768, dtype=np.float32)[k]
    fotos = {"a": b"0", "b": b"1", "c": b"2"}
    eventos = [{"id": "a", "label": "person", "start_time": 3}, {"id": "s", "label": "grito", "start_time": 2.5}, {"id": "b", "label": "car", "start_time": 2}]

    def pedir(ruta):
        if "thumbnail" in ruta:
            return fotos[ruta.split("/")[2]]
        return json.dumps([] if "before" in ruta else eventos).encode()

    miradas = []
    with tempfile.TemporaryDirectory() as d:
        s = Indice(d + "/x.db", lambda b: miradas.append(b) or eje(int(b)), lambda t: eje({"gato": 1}.get(t, 0)))
        assert s.buscar("gato") == []
        s.repasar(pedir)
        s.repasar(pedir)
        assert len(miradas) == 2 and s.buscar(" Gato ")[0] == ("b", 1.0) and s.buscar("x")[0][0] == "a" and s.buscar("  ") == []
        busca = {"7": {"texto": "gato", "minimo": .1}}
        for e in (eventos[0], eventos[2], eventos[2]):
            s.vistos.clear()
            s.sumar(e, pedir, busca, 50)
        assert s.coincidencias == [(50, "7", "b")]
        eventos.pop()
        s.repasar(pedir)
        assert [i for i, _ in s.buscar("gato")] == ["a"]
    m, n = Prestado(lambda: lambda x: x + 1), Prestado(lambda: lambda x: -x)
    assert m(1) == 2 and not Prestado.soltar(time.time()) and m.modelo and n(3) == -3 and m.modelo is None and m(2) == 3 and n.modelo is None
    assert not Prestado.soltar(time.time() + 31) and m.modelo is None and m(1) == 2
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    opinion.bajar(CARPETA, ORIGEN, ARCHIVOS)
    indice = Indice(CARPETA + "/indice.db", Prestado(cargar_vision), Prestado(cargar_texto))
    threading.Thread(target=vigilar, args=(indice,), daemon=True).start()

    class Pedidos(BaseHTTPRequestHandler):
        def do_GET(s):
            u = urlsplit(s.path)
            try:
                b, codigo = json.dumps(indice.coincidencias if u.path == "/coincidencias" else indice.buscar(parse_qs(u.query).get("texto", [""])[0])).encode(), 200
            except Exception as x:
                print("buscar:", type(x).__name__, x, flush=True)
                b, codigo = b"[]", 500
            s.send_response(codigo)
            s.send_header("Content-Length", str(len(b)))
            s.end_headers()
            s.wfile.write(b)

        def log_message(s, *a):
            pass

    print("listo", flush=True)
    ThreadingHTTPServer(("", 5000), Pedidos).serve_forever()
