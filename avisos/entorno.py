"""Imágenes del entorno a distintas horas: cuándo sacar cada una y qué cambió contra la anterior de la misma hora.

Un lugar es [x, y, k]: hacia dónde apunta la cámara, en puntos de la imagen del entorno, y cuánto más ancho es lo que abarca a esa altura
(mirando hacia abajo, la misma foto cubre más giro). x va de 0 a largo - ancho; y, de 0 a altura - alto."""
import math, os
from datetime import datetime, timedelta, timezone

MOMENTOS = {"amanecer": "Amanecer", "dia": "Día", "atardecer": "Atardecer", "noche": "Noche"}
LATITUD, LONGITUD = float(os.environ.get("LATITUD", -34.6)), float(os.environ.get("LONGITUD", -58.4))  # para la salida y puesta del sol
BLOQUE = 64  # puntos de lado de cada cuadradito que se compara


def sol(dia):
    """(salida, mediodía, puesta) del sol en segundos, con un par de minutos de error. dia: fecha local."""
    n, r = dia.timetuple().tm_yday, math.radians
    d, b = r(-23.44) * math.cos(2 * math.pi * (n + 10) / 365), 2 * math.pi * (n - 81) / 364
    ajuste = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    medio = datetime(dia.year, dia.month, dia.day, tzinfo=timezone.utc).timestamp() + (12 - LONGITUD / 15 - ajuste / 60) * 3600
    mitad = math.degrees(math.acos((math.sin(r(-.833)) - math.sin(r(LATITUD)) * math.sin(d)) / (math.cos(r(LATITUD)) * math.cos(d)))) / 15 * 3600
    return medio - mitad, medio, medio + mitad


def toca(ahora):
    """(momento, desde qué hora, cuántos segundos dura) si estamos en el rato de sacar esa imagen, o None. Sigue al sol, para poder comparar."""
    hoy = datetime.fromtimestamp(ahora).date()
    for dia in (hoy - timedelta(1), hoy):  # la noche de ayer puede seguir después de las 12
        sale, medio, pone = sol(dia)
        for m, t, dura in (("amanecer", sale + 900, 2700), ("dia", medio - 3600, 9000), ("atardecer", pone - 1200, 2400), ("noche", pone + 5400, 21600)):
            if t <= ahora < t + dura:
                return m, t, dura
    return None


def luz(ahora):
    """A qué momento se parece la luz de ahora."""
    sale, _, pone = sol(datetime.fromtimestamp(ahora).date())
    if ahora < sale - 1500 or ahora > pone + 1500:
        return "noche"
    return "amanecer" if ahora < sale + 5400 else "atardecer" if ahora > pone - 5400 else "dia"


def tapar(m):
    """La hora y el nombre escritos en la imagen no cuentan."""
    m[:60, :560] = m[-130:, :260] = 0
    return m


def rasgos(i):
    import cv2, numpy as np
    return cv2.SIFT_create(1200, 3, .04, 10, 1.6, cv2.CV_8U).detectAndCompute(i, tapar(np.full(i.shape[:2], 255, np.uint8)))


def rasgos_finos(i):
    """Más puntos y sin que pesen tanto el sol y las sombras, para reconocer un lugar con otra luz: (puntos, descripción)."""
    import cv2, numpy as np
    k, d = cv2.SIFT_create(3000, 3, .02, 10, 1.6).detectAndCompute(cv2.createCLAHE(4, (8, 8)).apply(i), tapar(np.full(i.shape[:2], 255, np.uint8)))
    if d is None or len(d) < 8:
        return None
    return np.float32([p.pt for p in k]), np.sqrt(d / (d.sum(1, keepdims=True) + 1e-6)).astype(np.float16)


def situar(ahora, refs, ancho, alto):
    """Hacia dónde apunta la cámara (x, y), o None. refs: [(lugar, rasgos_finos)]. Con otra luz cada foto da pocas coincidencias: tienen que estar de acuerdo dos o más."""
    import cv2, numpy as np
    votos = []
    for (x, y, k), r in refs:
        if ahora is None or r is None:
            continue
        s = r[1].astype(np.float32) @ ahora[1].astype(np.float32).T
        i, j = np.arange(len(s)), s.argmax(1)
        primero = s[i, j]
        s[i, j] = -1
        bien = 1 - primero < .64 * (1 - s.max(1))
        i, j, primero = i[bien], j[bien], primero[bien]
        orden = np.argsort(-primero)
        solo = orden[np.unique(j[orden], return_index=True)[1]]  # cada punto de ahora, con uno solo de la foto
        if len(solo) < 6:
            continue
        t, van = cv2.estimateAffinePartial2D(r[0][i[solo]], ahora[0][j[solo]], ransacReprojThreshold=8)
        if t is None or not .75 < math.hypot(*t[:, 0]) < 1.33 or abs(math.atan2(t[1, 0], t[0, 0])) > .25:
            continue
        dx, dy = t @ (ancho / 2, alto / 2, 1) - (ancho / 2, alto / 2)
        votos.append((int(van.sum()), float(x - dx * k), float(y - dy)))
    grupos = [[v for v in votos if abs(v[1] - x) < 90 and abs(v[2] - y) < 70] for _, x, y in votos]
    g = max(grupos, key=lambda g: sum(v[0] for v in g), default=[])
    n = sum(v[0] for v in g)
    if n < 25 and (len(g) < 2 or n < 12):
        return None
    return sum(v[0] * v[1] for v in g) / n, sum(v[0] * v[2] for v in g) / n


def pares(a, b):
    """Puntos iguales en dos imágenes: [(punto en a, punto en b)]."""
    import cv2
    if a[1] is None or b[1] is None or len(b[1]) < 2:
        return []
    m = [p[0] for p in cv2.BFMatcher().knnMatch(a[1], b[1], k=2) if len(p) == 2 and p[0].distance < .7 * p[1].distance]
    return [(a[0][p.queryIdx].pt, b[0][p.trainIdx].pt) for p in m]


def corrimiento(a, b, ancho, alto):
    """Cuánto se corrió el centro de la imagen a en la b: (dx, dy, cuántos puntos lo confirman) o None si no es la misma vista o está girada."""
    import cv2, numpy as np
    m = pares(a, b)
    if len(m) < 12:
        return None
    t, bien = cv2.estimateAffinePartial2D(*(np.float32([p[j] for p in m]) for j in (0, 1)), ransacReprojThreshold=8)
    if t is None or bien.sum() < 12 or not .75 < math.hypot(*t[:, 0]) < 1.33 or abs(math.atan2(t[1, 0], t[0, 0])) > .25:
        return None
    x, y = t @ (ancho / 2, alto / 2, 1) - (ancho / 2, alto / 2)
    return float(x), float(y), int(bien.sum())


def reconocer(r, lugar, refs, lugares, ancho, alto):
    """La foto de antes que mejor coincide con una nueva: (cuál, transformación de antes a ahora, x, y de la nueva según la de antes) o None."""
    import cv2, numpy as np
    mejor = (14, None)
    for i, (ref, (x, y, k)) in enumerate(zip(refs, lugares)):
        m = pares(ref, r) if abs(x - lugar[0]) < 1.2 * ancho * k and abs(y - lugar[1]) < .8 * alto else []
        if len(m) <= mejor[0]:
            continue
        a, b = (np.float32([p[j] for p in m]) for j in (0, 1))
        h, bien = cv2.findHomography(a, b, cv2.RANSAC, 6)
        if h is not None and bien.sum() > mejor[0]:
            dx, dy = np.median((b - a)[bien.ravel() == 1], 0)
            mejor = (int(bien.sum()), (i, h, float(x - dx * k), float(y - dy)))
    return mejor[1]


def parecido(a, b, vale):
    """De cada cuadradito, cuánto se parece el dibujo (no el brillo): 1 igual, 0 nada que ver, nan sin datos."""
    import cv2, numpy as np
    f, c = a.shape[0] // BLOQUE, a.shape[1] // BLOQUE
    cortar = lambda i: i[:f * BLOQUE, :c * BLOQUE].reshape(f, BLOQUE, c, BLOQUE).swapaxes(1, 2).reshape(f, c, -1)
    x, y = (cortar(cv2.GaussianBlur(i, (9, 9), 0).astype(np.float32)) for i in (a, b))
    x, y = x - x.mean(2, keepdims=True), y - y.mean(2, keepdims=True)
    r = ((x * y).mean(2) + 25) / (x.std(2) * y.std(2) + 25)  # 25: que el ruido de una pared lisa no parezca un cambio
    r[cortar(vale).min(2) == 0] = np.nan
    return r


def comparar(antes, ahora, largo, altura):
    """antes y ahora: (fotos, lugares, rasgos). Devuelve (veredicto, mapa de parecido).
    Veredicto: "nuevo" si antes no se miró a esa altura, "oscuro" si no hay de dónde agarrarse, "movida" si no se reconoce el lugar o está corrido,
    "igual" si es el mismo lugar."""
    import cv2, numpy as np
    alto, ancho = ahora[0][0].shape
    hay, sirven, vistas = 0, 0, []
    for foto, lugar, r in zip(*ahora):
        if not any(abs(y - lugar[1]) < .4 * alto for _, y, _ in antes[1]):
            continue
        hay += 1
        if len(r[0]) >= 150:
            sirven += 1
            v = reconocer(r, lugar, antes[2], antes[1], ancho, alto)
            if v:
                vistas.append((foto, lugar, v))
    if not hay or sirven < 3:
        return "oscuro" if hay else "nuevo", None
    if len(vistas) < max(2, .3 * sirven) or abs(np.median([v[2] - l[0] for _, l, v in vistas])) > .3 * ancho:
        return "movida", None
    mapa = np.full((altura // BLOQUE + 2, largo // BLOQUE + 2), np.nan, np.float32)
    for foto, (_, _, k), (i, h, x, y) in vistas:
        vale = cv2.warpPerspective(tapar(np.full((alto, ancho), 255, np.uint8)), h, (ancho, alto), flags=cv2.INTER_NEAREST)
        p = parecido(cv2.warpPerspective(antes[0][i], h, (ancho, alto)), foto, tapar(vale))
        p = cv2.resize(p, (round(p.shape[1] * k), p.shape[0]), interpolation=cv2.INTER_NEAREST)
        f, c = max(round(y / BLOQUE), 0), round((x + ancho * (1 - k) / 2) / BLOQUE)
        a, b = max(c, 0), min(c + p.shape[1], mapa.shape[1])
        if b > a:
            parte = mapa[f:f + p.shape[0], a:b]
            parte[:] = np.fmax(parte, p[:parte.shape[0], a - c:b - c])  # si en alguna foto está igual, está igual
    return "igual", mapa


def cambios(mapa, media, veces):
    """Partes [(desde, hasta, arriba, abajo)] que cambiaron, de 0 a 1. Lo que cambia siempre (hojas, sombras) no cuenta: por eso hacen falta días de historia."""
    import cv2, numpy as np
    if veces < 2:
        return []
    with np.errstate(invalid="ignore"):
        raro = ((mapa < .3) & (media > .6)).astype(np.uint8)
    _, marcas, datos, _ = cv2.connectedComponentsWithStats(cv2.dilate(raro, np.ones((3, 3), np.uint8)), connectivity=8)  # junta lo que está casi pegado
    partes = []
    for i in range(1, len(datos)):
        ys, xs = np.nonzero(raro * (marcas == i))
        if len(ys) >= 3:
            partes.append((float(xs.min() / mapa.shape[1]), float((xs.max() + 1) / mapa.shape[1]), float(ys.min() / mapa.shape[0]), float((ys.max() + 1) / mapa.shape[0])))
    return sorted(partes)


def aprender(mapa, media, veces):
    """Suma esta comparación al promedio de cada cuadradito (pesan las últimas 10)."""
    import numpy as np
    if media is None or media.shape != mapa.shape:
        return mapa.copy(), 1
    sin = np.isnan(media)
    nueva = media + (mapa - media) / min(veces + 1, 10)
    return np.where(sin, mapa, np.where(np.isnan(mapa), media, nueva)), veces + 1


def tramo(a, b, vista, final):
    """Menor cantidad de vistas que cubren de a hasta b, repartidas hacia adentro: la primera arranca en a y la última termina en b."""
    n = 1 if b - a <= 1.1 * vista else math.ceil((b - a - vista) / (.85 * vista) - .1) + 1  # se pisan cerca de un 15 %: los bordes deforman
    lugares = [(a + b - vista) / 2] if n == 1 else [a + i * (b - a - vista) / (n - 1) for i in range(n)]
    return [min(max(l, 0), max(final - vista, 0)) for l in lugares]


def recorrido(areas, largo, altura, ancho, alto, escala):
    """Pocas paradas [(x, y)] que cubren las áreas [(x0, x1, y0, y1)]. escala(y): cuánto más ancho se ve a esa altura."""
    def grilla(x0, x1, y0, y1):
        for y in tramo(y0, y1, alto, altura):
            w = ancho * escala(y)
            for x in tramo(x0, x1, w, max(largo, w)):
                yield min(max(x + (w - ancho) / 2, 0), largo - ancho), y

    def cubre(p, puntos):  # sin contar los bordes de la vista, que deforman, salvo donde la cámara ya no gira más
        w, (x, y) = ancho * escala(p[1]), p
        medio = x + ancho / 2
        x0, x1 = medio - (.425 if x > 0 else .5) * w - 1, medio + (.425 if x < largo - ancho else .5) * w + 1
        y0, y1 = y + (.075 if y > 0 else 0) * alto - 1, y + (.925 if y < altura - alto else 1) * alto + 1
        return {q for q in puntos if x0 <= q[0] <= x1 and y0 <= q[1] <= y1}

    puntos = {(a + (b - a) * i / 24, c + (d - c) * j / 24) for a, b, c, d in areas for i in range(25) for j in range(25)}
    opciones = [p for a in areas for p in grilla(*a)]
    falta = set().union(*(cubre(p, puntos) for p in opciones)) if opciones else set()
    for i, a in enumerate(areas):  # una sola vista puede servir para dos áreas vecinas
        for b in areas[:i]:
            opciones += grilla(min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]))
    vistas, elegidas = [(p, cubre(p, puntos)) for p in opciones], []
    while falta:
        p, c = max(vistas, key=lambda v: len(v[1] & falta))
        elegidas.append(p)
        falta -= c
    for p in list(elegidas):  # saca las que al final quedaron de más
        otras = [q for q in elegidas if q != p]
        if otras and set().union(*(cubre(q, puntos) for q in otras)) >= set().union(*(cubre(q, puntos) for q in elegidas)):
            elegidas = otras
    filas = []
    for p in sorted(elegidas, key=lambda p: p[1]):  # de arriba hacia abajo, yendo y viniendo
        if filas and p[1] - filas[-1][0][1] < .3 * alto:
            filas[-1].append(p)
        else:
            filas.append([p])
    return [(round(x), round(y)) for n, f in enumerate(filas) for x, y in sorted(f, reverse=n % 2 == 1)]


def probar():
    import cv2, numpy as np
    todo = cv2.GaussianBlur(np.random.default_rng(3).integers(0, 256, (1400, 3000), np.uint8), (0, 0), 3)
    todo = cv2.normalize(todo, None, 0, 255, cv2.NORM_MINMAX)
    vista = lambda x, y: todo[y:y + 648, x:x + 1152]
    refs = [((x, 100, 1), rasgos_finos(vista(x, 100))) for x in (0, 600, 1200)]
    x, y = situar(rasgos_finos((vista(700, 180) * .5 + 60).astype(np.uint8)), refs, 1152, 648)  # con menos luz
    assert abs(x - 700) < 6 and abs(y - 180) < 6, (x, y)
    assert situar(rasgos_finos(todo[700:1348, 1848:3000][::-1].copy()), refs, 1152, 648) is None and situar(None, refs, 1152, 648) is None
    hora = lambda t: datetime.fromtimestamp(t, timezone(timedelta(hours=-3))).strftime("%H:%M")
    if (LATITUD, LONGITUD) == (-34.6, -58.4):  # Buenos Aires: 5:41 y 20:09 en diciembre, 8:01 y 17:50 en junio
        for f, sale, pone in ((datetime(2026, 12, 28), "05:41", "20:09"), (datetime(2026, 6, 21), "08:00", "17:50")):
            a, _, b = sol(f)
            assert abs(a - datetime.fromisoformat(f"{f:%Y-%m-%d}T{sale}-03:00").timestamp()) < 300, hora(a)
            assert abs(b - datetime.fromisoformat(f"{f:%Y-%m-%d}T{pone}-03:00").timestamp()) < 300, hora(b)
    sale, medio, pone = sol(datetime(2026, 12, 28))
    assert [toca(t) and toca(t)[0] for t in (sale + 1000, medio + 60, pone - 1000, pone + 8000, pone + 17000, pone + 3600, sale)] == [
        "amanecer", "dia", "atardecer", "noche", "noche", None, None]
    assert [luz(t) for t in (sale, medio, pone, pone + 3600)] == ["amanecer", "dia", "atardecer", "noche"]
    uno = lambda y: 1
    r = lambda *areas: recorrido(list(areas), 9000, 2200, 1000, 700, uno)
    assert r() == [] and r((2000, 2300, 100, 300)) == [(1650, 0)]
    assert r((2000, 4000, 0, 700)) == [(2000, 0), (2500, 0), (3000, 0)]  # no se pasa del borde del área
    assert len(r((2000, 2300, 0, 300), (2500, 2800, 100, 400))) == 1 and len(r((1000, 1800, 0, 700), (5000, 5800, 0, 700))) == 2
    ps = r((2000, 3800, 200, 1500))
    assert len(ps) == 4 and [p[1] for p in ps] == [200, 200, 800, 800] and ps[1][0] == ps[2][0] == 2800, ps
    assert len(recorrido([(2000, 3800, 1400, 2100)], 9000, 2200, 1000, 700, lambda y: 1 + y / 1400)) == 1  # hacia abajo una vista abarca más
    assert r((8900, 9000, 2100, 2200)) == [(8000, 1500)] and r((0, 50, 0, 50)) == [(0, 0)]
    try:
        import cv2, numpy as np
    except ImportError:
        return print("pruebas bien (sin las de imagen: falta OpenCV)")
    # Un mundo inventado de 5000 por 1300 puntos y una cámara que ve 1280 por 720
    azar = np.random.default_rng(1)
    def mundo(semilla):
        g = np.random.default_rng(semilla)
        m = np.full((1300, 5000), 120, np.uint8)
        for _ in range(1300):
            x, y, w, h = g.integers(0, 5000), g.integers(0, 1300), g.integers(20, 160), g.integers(20, 160)
            cv2.rectangle(m, (int(x), int(y)), (int(x + w), int(y + h)), int(g.integers(20, 235)), -1)
        return m
    def vuelta(m, corrido=0, brillo=1, alturas=(0, 500)):
        lugares = [[k * 440 + int(azar.integers(-60, 60)) * (k > 0), y, 1] for y in alturas for k in range(6)]
        fotos = [np.clip(m[y:y + 720, x + corrido:x + corrido + 1280] * brillo + azar.normal(0, 4, (720, 1280)), 0, 255).astype(np.uint8) for x, y, _ in lugares]
        return fotos, lugares, [rasgos(f) for f in fotos]
    m = mundo(1)
    uno, otro = vuelta(m), vuelta(m, brillo=.7)
    d = corrimiento(uno[2][0], uno[2][1], 1280, 720)
    assert abs(d[0] + uno[1][1][0]) < 4 and abs(d[1]) < 4
    v, mapa = comparar(uno, otro, 5000, 1300)
    assert v == "igual" and np.nanmin(mapa) > .5
    media, n = aprender(mapa, None, 0)
    media, n = aprender(mapa, media, n)
    assert n == 2 and cambios(mapa, media, n) == []
    con = m.copy()
    con[800:1100, 2000:2300] = mundo(5)[800:1100, 2000:2300]  # aparece algo: de 40 a 46 a lo ancho, de 62 a 85 de alto
    v, mapa = comparar(uno, vuelta(con), 5000, 1300)
    c = cambios(mapa, media, n)
    assert v == "igual" and len(c) == 1 and .36 < c[0][0] < .43 and .43 < c[0][1] < .49 and .5 < c[0][2] < .68 and .75 < c[0][3] < .92, c
    assert cambios(mapa, media, 1) == [] and cambios(mapa, mapa, 5) == []  # sin historia, o si siempre es así, no avisa
    assert comparar(uno, vuelta(mundo(2)), 5000, 1300)[0] == "movida"
    assert comparar(uno, vuelta(m, 700), 5000, 1300)[0] == "movida"
    assert comparar(uno, vuelta(m * 0), 5000, 1300)[0] == "oscuro"
    assert comparar(vuelta(m, alturas=(0,)), vuelta(m, alturas=(500,)), 5000, 1300)[0] == "nuevo"
    print("pruebas bien")


if __name__ == "__main__":
    probar()
