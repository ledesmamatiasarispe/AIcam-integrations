"""Segunda mirada: un modelo más grande (RF-DETR) que corre en la placa de video, sin cargar al procesador.
Uso: mirada.py | mirada.py probar
Es más lento que el del motor (cerca de un segundo por imagen), así que mira solo pedazos elegidos: lo que se mueve y el motor no supo qué era, y las personas
que el motor marcó, para descartar las falsas. Si este programa falla, mirar() devuelve None y todo sigue como si no existiera."""
import hashlib, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

DONDE, MODELO = "http://mirada:5000", "/datos/mirada/rfdetr-medium.onnx"
ORIGEN = "https://huggingface.co/onnx-community/rfdetr_medium-ONNX/resolve/8553cefdd984bbaeb9d9ca8743d6a6a1c3e29dce/onnx/model.onnx"
HUELLA = "768928acf337ac86d069c9d55a929e11e563c1e1d272a3ffc9366248d66b2654"
LADO, MINIMO = 576, .1
QUE = {1: "person", 2: "bicycle", 3: "car", 4: "motorcycle", 17: "cat", 18: "dog"}  # número en este modelo, que no es el mismo que en el del motor
falla = [0]


def mirar(jpg):
    """[(qué, seguridad, caja de 0 a 1)] de lo que hay en la imagen, o None si la segunda mirada no está disponible."""
    if time.time() - falla[0] < 20:
        return None
    try:
        with urlopen(Request(DONDE, jpg), timeout=8) as r:
            return [tuple(v) for v in json.load(r)]
    except Exception as x:
        falla[0] = time.time()
        print("segunda mirada:", type(x).__name__, x, flush=True)
        return None


def lo_que_hay(cajas, puntos):
    """cajas: centro y tamaño de 0 a 1. puntos: uno por cada cosa que conoce el modelo, sin convertir a seguridad."""
    import numpy as np
    seguro = 1 / (1 + np.exp(-puntos))
    return [(que, round(float(seguro[i, n]), 3), [float(v) for v in (*(cajas[i, :2] - cajas[i, 2:] / 2), *(cajas[i, :2] + cajas[i, 2:] / 2))])
            for n, que in QUE.items() for i in np.flatnonzero(seguro[:, n] >= MINIMO)]


def cargar():
    import cv2, numpy as np, onnxruntime as ort
    if not os.path.exists(MODELO):
        os.makedirs(os.path.dirname(MODELO), exist_ok=True)
        with urlopen(ORIGEN, timeout=120) as r:
            b = r.read()
        if hashlib.sha256(b).hexdigest() != HUELLA:
            raise ValueError("el modelo no es el archivo esperado")
        with open(MODELO + ".tmp", "wb") as f:
            f.write(b)
        os.replace(MODELO + ".tmp", MODELO)
    o = ort.SessionOptions()
    o.log_severity_level = 3
    s, candado = ort.InferenceSession(MODELO, o, providers=["WebGpuExecutionProvider", "CPUExecutionProvider"]), threading.Lock()
    if "WebGpuExecutionProvider" not in s.get_providers():
        raise RuntimeError("no se puede usar la placa de video")  # con el procesador le sacaría lugar al motor
    entrada, media, desvio = s.get_inputs()[0].name, np.array([.485, .456, .406], np.float32), np.array([.229, .224, .225], np.float32)

    def ver(jpg):
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), 1)
        x = cv2.cvtColor(cv2.resize(img, (LADO, LADO), interpolation=cv2.INTER_AREA if min(img.shape[:2]) > LADO else cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        with candado:
            r = s.run(None, {entrada: ((x.astype(np.float32) / 255 - media) / desvio).transpose(2, 0, 1)[None]})
        return lo_que_hay(next(v[0] for v in r if v.shape[-1] == 4), next(v[0] for v in r if v.shape[-1] > 10))

    ver(cv2.imencode(".jpg", np.zeros((LADO, LADO, 3), np.uint8))[1].tobytes())  # la primera tarda más
    return ver


def probar():
    import numpy as np
    p = np.full((2, 91), -9.)
    p[1, 17] = 1
    assert [(q, s, [round(k, 3) for k in c]) for q, s, c in lo_que_hay(np.array([[.5, .5, 1, 1], [.3, .4, .2, .4]]), p)] == [("cat", .731, [.2, .2, .4, .6])]
    global DONDE
    DONDE, antes = "http://127.0.0.1:1", DONDE
    assert mirar(b"") is None and falla[0]
    DONDE, falla[0] = antes, 0
    print("pruebas bien")


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
        sys.exit()
    ver = cargar()
    print("lista", flush=True)

    class Pedidos(BaseHTTPRequestHandler):
        def do_POST(s):
            try:
                b, codigo = json.dumps(ver(s.rfile.read(int(s.headers["Content-Length"])))).encode(), 200
            except Exception as x:
                print("mirada:", type(x).__name__, x, flush=True)
                b, codigo = b"[]", 500
            s.send_response(codigo)
            s.send_header("Content-Length", str(len(b)))
            s.end_headers()
            s.wfile.write(b)

        def log_message(s, *a):
            pass

    ThreadingHTTPServer(("", 5000), Pedidos).serve_forever()
