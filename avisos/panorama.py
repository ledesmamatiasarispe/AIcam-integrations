"""Une las fotos de una vuelta en una sola imagen, como la panorámica de un teléfono.

La imagen es una esfera estirada: a lo ancho, el giro; en altura, la inclinación; las dos a f puntos por radián.
Primero ajusta el lente y hacia dónde apuntaba cada foto para que coincidan entre sí; después empareja el brillo, elige costuras que esquivan
los objetos y difumina las uniones."""
import math
from concurrent.futures import ThreadPoolExecutor
from entorno import pares

GIRO = math.radians(355)  # lo que giran de tope a tope, salvo que su modelo diga otra cosa (ver camaras.py)
HILOS = 6


def rayos(p, tam, f, k1, k2, pan, tilt, roll):
    """Hacia dónde mira cada punto de una foto. El lente es de tipo ojo de pez: la distancia al centro es casi el ángulo."""
    import numpy as np
    x, y = (p[:, 0] - tam[0] / 2) / f, (p[:, 1] - tam[1] / 2) / f
    r = np.hypot(x, y) + 1e-9
    a = r * (1 + k1 * r**2 + k2 * r**4)
    x, y, z = x * np.sin(a) / r, y * np.sin(a) / r, np.cos(a)
    c, s = np.cos(roll), np.sin(roll)
    x, y = c * x - s * y, s * x + c * y
    c, s = np.cos(tilt), np.sin(tilt)  # positivo: mira hacia abajo
    y, z = c * y + s * z, -s * y + c * z
    c, s = np.cos(pan), np.sin(pan)
    return np.stack([c * x + s * z, y, -s * x + c * z], 1)


def coincidencias(refs, pan, tilt):
    """Puntos iguales entre fotos vecinas: [(i, j, puntos en i, puntos en j)]."""
    import cv2, numpy as np
    vuelta = lambda a: abs((a + math.pi) % (2 * math.pi) - math.pi)

    def par(ij):
        i, j = ij
        m = pares(refs[i], refs[j])
        if len(m) < 20:
            return None
        a, b = (np.float32([p[k] for p in m]) for k in (0, 1))
        h, bien = cv2.findHomography(a, b, cv2.RANSAC, 5)
        if h is None or bien.sum() < 20:
            return None
        s = np.random.default_rng(0).permutation(np.flatnonzero(bien.ravel()))[:25]
        return i, j, a[s], b[s]

    vecinas = [(i, j) for i in range(len(refs)) for j in range(i) if vuelta(pan[i] - pan[j]) < 1.05 and abs(tilt[i] - tilt[j]) < .6]
    with ThreadPoolExecutor(HILOS) as e:
        return [m for m in e.map(par, vecinas) if m]


def ajustar(refs, filas, tam, inicio, firme=1, lente=1):
    """Prueba con distintas inclinaciones, porque no se sabe cuál de las vueltas mira derecho, y se queda con la que mejor encaja. Ver ajustar_desde."""
    corridas = (0,) if firme > 1 else (0, -.35, .35, -.7)
    pruebas = [ajustar_desde(refs, filas, tam, {**inicio, "tilt": [t + c for t in inicio["tilt"]]}, firme, max(firme, lente)) for c in corridas]
    return min(pruebas, key=lambda s: s["error"] or 99)


def descubrir(ajuste, ancho, ultima):
    """Lente y giro de un modelo que no se conoce. ajuste: función (f, k1, k2, confianza, giro); ultima: puntos que giró de tope a tope."""
    mejor = None
    for f in (.7 * ancho, .85 * ancho, ancho):
        sol = ajuste(f, .1, 0, 1, min(ultima / f, GIRO))
        for _ in range(2):  # con el lente mejor medido, el giro sale mejor, y al revés
            if not sol["error"]:
                break
            if not mejor or sol["error"] < mejor["error"]:
                mejor = sol
            sol = ajuste(sol["f"], sol["k1"], sol["k2"], 1, min(ultima / sol["f"], GIRO))
        if sol["error"] and sol["error"] < (mejor["error"] if mejor else 99):
            mejor = sol
    return mejor or sol


def ajustar_desde(refs, filas, tam, inicio, firme, lente):
    """Lente y dirección de cada foto. filas: a qué vuelta pertenece cada una (0, 1, ...). El motor gira siempre lo mismo entre foto y foto, salvo la
    última de cada vuelta, que está en el tope: eso guía donde no hay de qué agarrarse, como una pared lisa.
    inicio: {f, k1, k2, paso, fin, tilt: [uno por vuelta]}; firme y lente: cuánto confiar en él (1 o 30), en todo o solo en f, k1 y k2. Devuelve lo mismo, ajustado, más pan, tilts y roll de cada foto y el error en puntos."""
    import numpy as np
    from scipy.optimize import least_squares
    from scipy.sparse import lil_matrix
    n, filas, nf, f0 = len(refs), np.array(filas), max(filas) + 1, inicio["f"]
    orden = np.concatenate([np.arange((filas == v).sum()) for v in range(nf)])
    ultima = np.append(filas[1:] != filas[:-1], True)
    fijos = 5 + nf

    def abrir(q):
        d = q[fijos:].reshape(3, -1) / 100
        return q[0] * f0, q[1], q[2], np.where(ultima, q[4], orden * q[3]) + d[0], q[5:fijos][filas] + d[1], d[2]

    def salida(q, error):
        f, k1, k2, pan, tilts, roll = abrir(q)
        return dict(f=float(f), k1=float(k1), k2=float(k2), paso=float(q[3]), fin=float(q[4]), tilt=[float(t) for t in q[5:fijos]],
                    pan=pan, tilts=tilts, roll=roll, error=error)

    q0 = np.concatenate([[1, inicio["k1"], inicio["k2"], inicio["paso"], inicio["fin"]], inicio["tilt"], np.zeros(3 * n)])
    _, _, _, pan, tilts, _ = abrir(q0)
    m = coincidencias(refs, pan, tilts)
    if len(m) < n / 3:
        return salida(q0, None)  # casi no hay luz: queda lo que se sabe del motor
    i, j = (np.concatenate([[x[k]] * len(x[2]) for x in m]) for k in (0, 1))
    a, b = (np.concatenate([x[k] for x in m]) for k in (2, 3))

    def error(q):
        f, k1, k2, pan, tilts, roll = abrir(q)
        d = q[fijos:].reshape(3, -1)
        e = (rayos(a, tam, f, k1, k2, pan[i], tilts[i], roll[i]) - rayos(b, tam, f, k1, k2, pan[j], tilts[j], roll[j])) * f
        return np.concatenate([e.ravel(), d[0] * 4, d[1] * 12, d[2] * 12, (q[:3] - q0[:3]) * (100 * lente, 20 * lente, 20 * lente), (q[3:fijos] - q0[3:fijos]) * 20 * firme])

    k, r = len(i), np.arange(len(i))
    forma = lil_matrix((3 * k + 3 * n + fijos, fijos + 3 * n), dtype=int)
    forma[:3 * k, :fijos] = 1
    for eje in range(3):
        for c in range(3):
            forma[3 * r + eje, fijos + c * n + i] = forma[3 * r + eje, fijos + c * n + j] = 1
    forma[3 * k + np.arange(3 * n), fijos + np.arange(3 * n)] = 1
    forma[3 * k + 3 * n + np.arange(fijos), np.arange(fijos)] = 1
    tope = np.concatenate([[.2, .5, .5, .2, .15], np.full(nf, .25), np.repeat([14, 5, 6], n)])  # ninguna foto puede irse lejos de donde apuntó el motor
    s = least_squares(error, q0, bounds=(q0 - tope, q0 + tope), jac_sparsity=forma, loss="soft_l1", f_scale=2, x_scale="jac", max_nfev=60)
    e = float(np.median(np.linalg.norm(error(s.x)[:3 * k].reshape(-1, 3), axis=1)))
    return salida(s.x, e) if e < 8 else salida(q0, None)


def unir(fotos, sol, marco, escala=.5):
    """Una sola imagen en color. marco: (giro del borde izquierdo, inclinación del borde de arriba, ancho y alto en radianes)."""
    import cv2, numpy as np
    alto, ancho = fotos[0].shape[:2]
    f, px, n = sol["f"], sol["f"] * escala, len(fotos)
    izq, arriba, w, h = marco
    W, H = round(w * px), round(h * px)
    radios = np.linspace(0, 1.2, 2000)
    angulos = radios * (1 + sol["k1"] * radios**2 + sol["k2"] * radios**4)

    def proyectar(i):
        pan, tilt, roll = sol["pan"][i], sol["tilts"][i], sol["roll"][i]
        ensancha = min(1 / max(math.cos(tilt), .05), 6)
        mx, my = int(ancho / 2 * escala * 1.35 * ensancha) + 8, int(alto / 2 * escala * 1.5) + 8
        cx, cy = (pan - izq) * px, (tilt - arriba) * px
        a, b, c, d = max(int(cx - mx), 0), min(int(cx + mx), W), max(int(cy - my), 0), min(int(cy + my), H)
        X, Y = np.meshgrid(np.arange(a, b) / px + izq - pan, np.arange(c, d) / px + arriba)
        x, y, z = np.sin(X) * np.cos(Y), np.sin(Y), np.cos(X) * np.cos(Y)
        co, se = math.cos(tilt), math.sin(tilt)
        y, z = co * y - se * z, se * y + co * z
        co, se = math.cos(roll), math.sin(roll)
        x, y = co * x + se * y, -se * x + co * y
        lejos = np.hypot(x, y) + 1e-9
        r = np.interp(np.arctan2(lejos, z), angulos, radios, right=9) * f / lejos
        u, v = (x * r + ancho / 2).astype(np.float32), (y * r + alto / 2).astype(np.float32)
        vale = (u > 4) & (u < ancho - 5) & (v > 4) & (v < alto - 5)
        escrito = vale & ((v < 45) & (u < 330) | (v > alto - 130) & (u < 260))  # la hora y el nombre: ahí se prefiere otra foto
        return (a, c), cv2.remap(fotos[i], u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE), vale, escrito

    with ThreadPoolExecutor(HILOS) as e:
        partes = list(e.map(proyectar, range(n)))
    cubierto = np.zeros((H, W), bool)
    for (x, y), _, vale, escrito in partes:
        cubierto[y:y + vale.shape[0], x:x + vale.shape[1]] |= vale & ~escrito
    partes = [(p, o, (vale & ~(escrito & cubierto[p[1]:p[1] + vale.shape[0], p[0]:p[0] + vale.shape[1]])).astype(np.uint8) * 255) for p, o, vale, escrito in partes]
    # brillo: cada foto se acerca al de sus vecinas donde se pisan
    filas, faltan = [np.eye(n) * .5], [np.zeros(n)]
    chicas = [((x // 4, y // 4), cv2.resize(o, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA), cv2.resize(m, None, fx=.25, fy=.25, interpolation=cv2.INTER_NEAREST)) for (x, y), o, m in partes]
    for i in range(n):
        for j in range(i):
            (x, y), o, m = chicas[i]
            (x2, y2), o2, m2 = chicas[j]
            a, b, c, d = max(x, x2), min(x + m.shape[1], x2 + m2.shape[1]), max(y, y2), min(y + m.shape[0], y2 + m2.shape[0])
            if b - a < 8 or d - c < 8:
                continue
            s, s2 = (slice(c - y, d - y), slice(a - x, b - x)), (slice(c - y2, d - y2), slice(a - x2, b - x2))
            juntos = (m[s] > 0) & (m2[s2] > 0)
            if juntos.sum() > 80:
                peso, fila = min(math.sqrt(juntos.sum()) / 25, 2), np.zeros(n)
                fila[i], fila[j] = peso, -peso
                filas.append(fila[None])
                faltan.append([peso * math.log((o2[s2][juntos].mean() + 4) / (o[s][juntos].mean() + 4))])
    ganancia = np.linalg.lstsq(np.vstack(filas), np.concatenate(faltan), rcond=None)[0]
    ganancia = np.exp(np.clip(ganancia - np.median(ganancia), -.7, .5))

    def aclarar(o, g):  # aclara sin quemar lo que ya es claro
        t = np.arange(256) / 255
        curva = t * g if g <= 1 else 1 - (1 - t) ** g
        return cv2.LUT(o, np.clip(curva * 255, 0, 255).astype(np.uint8))

    costuras = cv2.detail_GraphCutSeamFinder("COST_COLOR_GRAD").find(
        [cv2.UMat(aclarar(o, g).astype(np.float32)) for (_, o, _), g in zip(chicas, ganancia)], [p for p, _, _ in chicas], [cv2.UMat(m) for _, _, m in chicas])
    mezcla = cv2.detail_MultiBandBlender(0, 5)
    mezcla.prepare((0, 0, W, H))
    for (p, o, m), costura, g in zip(partes, costuras, ganancia):
        costura = cv2.dilate(costura.get() if isinstance(costura, cv2.UMat) else costura, None)
        costura = cv2.resize(costura, (m.shape[1], m.shape[0]), interpolation=cv2.INTER_LINEAR)
        mezcla.feed(aclarar(o, g).astype(np.int16), ((costura > 127) & (m > 0)).astype(np.uint8) * 255, p)
    return np.clip(mezcla.blend(None, None)[0], 0, 255).astype(np.uint8)


def probar():
    try:
        import cv2, numpy as np
    except ImportError:
        return print("pruebas bien (sin las de imagen: falta OpenCV)")
    from entorno import rasgos
    azar, px, tam = np.random.default_rng(2), 500, (640, 360)
    mundo = np.full((900, 3700, 3), 120, np.uint8)  # una esfera inventada, a 500 puntos por radián; el centro de altura es la fila 450
    for _ in range(4000):
        x, y, w, h = (int(v) for v in (azar.integers(0, 3700), azar.integers(0, 900), azar.integers(8, 90), azar.integers(8, 90)))
        cv2.rectangle(mundo, (x, y), (x + w, y + h), [int(c) for c in azar.integers(20, 235, 3)], -1)
    X, Y = np.meshgrid(np.arange(tam[0]), np.arange(tam[1]))
    puntos = np.stack([X.ravel(), Y.ravel()], 1)
    fotos, reales = [], []
    for tilt in (-.1, .3):
        for k in range(8):
            pan = .55 * k + azar.normal(0, .015) * (k > 0) if k < 7 else 3.7
            v = rayos(puntos, tam, 500, .03, 0, pan, tilt, .01)
            giro = (np.arctan2(v[:, 0], v[:, 2]) - pan + math.pi) % (2 * math.pi) - math.pi + pan
            u, w = giro * px + 500, np.arcsin(v[:, 1]) * px + 450
            foto = cv2.remap(mundo, u.reshape(X.shape).astype(np.float32), w.reshape(X.shape).astype(np.float32), cv2.INTER_LINEAR)
            fotos.append(np.clip(foto * azar.uniform(.85, 1.1), 0, 255).astype(np.uint8))
            reales.append(pan)
    refs = [rasgos(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)) for f in fotos]
    inicio = dict(f=480, k1=0, k2=0, paso=.54, fin=3.75, tilt=[-.12, .28])
    s = ajustar(refs, [0] * 8 + [1] * 8, tam, inicio)
    assert s["error"] and s["error"] < 1.5 and abs(s["f"] - 500) < 10 and np.abs(s["pan"] - s["pan"][0] - reales).max() < .02, s
    o = unir(fotos, s, (-.4, -.3, 4.5, .8), 1)
    d = 500 - .4 * 500 + s["pan"][0] * 500
    esperado = cv2.resize(mundo[300:700, round(d):round(d) + 2250], (o.shape[1], o.shape[0]))
    assert np.corrcoef(o[60:-60, 100:-200].ravel(), esperado[60:-60, 100:-200].ravel())[0, 1] > .8
    negras = [rasgos(np.zeros((360, 640), np.uint8))] * 16
    s = ajustar(negras, [0] * 8 + [1] * 8, tam, inicio)  # sin luz queda lo que se sabe del motor
    assert s["error"] is None and abs(s["pan"][3] - 1.62) < 1e-9 and s["pan"][7] == 3.75
    print("pruebas bien")


if __name__ == "__main__":
    probar()
