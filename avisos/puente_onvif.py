"""Puente ONVIF hacia las cámaras.
Cada cámara tiene su puerto (ver camaras.py). Les saca los prefijos XML (ns0:) que traen algunos pedidos, porque algunas los rechazan; corrige la dirección que
informan, que a veces es vieja; y a las que giran al revés les cambia izquierda por derecha."""
import os, re, sys, threading, time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape, quoteattr

import camaras, dvrip

SOAP = "http://www.w3.org/2003/05/soap-envelope"


def sin_prefijos(e, padre=""):
    ns, _, nombre = e.tag[1:].rpartition("}") if e.tag[0] == "{" else ("", "", e.tag)
    if ns == SOAP:
        nombre, abre = "s:" + nombre, f' xmlns:s="{SOAP}"' if nombre == "Envelope" else ""
        ns = padre
    else:
        abre = f' xmlns="{ns}"' if ns != padre else ""
    abre += "".join(f" {k}={quoteattr(v)}" for k, v in e.attrib.items() if k[0] != "{")
    return f"<{nombre}{abre}>{escape(e.text or '')}{''.join(sin_prefijos(h, ns) for h in e)}</{nombre}>"


def invertir(raiz):
    for mov in ("ContinuousMove", "RelativeMove"):
        for m in raiz.iter("{http://www.onvif.org/ver20/ptz/wsdl}" + mov):
            for p in m.iter("{http://www.onvif.org/ver10/schema}PanTilt"):
                p.set("x", str(-float(p.get("x", 0))))
    return raiz


manual = {}  # puerto: última vez que alguien movió la cámara a mano


class Puente(BaseHTTPRequestHandler):
    def do_GET(self):
        """Segundos desde el último movimiento a mano, para que la ronda no le pelee el control a nadie."""
        b = str(time.time() - manual.get(self.server.server_port, 0)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        try:
            raiz = ET.fromstring(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            c = next(c for c in camaras.cargar().values() if c.get("puerto") == self.server.server_port)  # se lee cada vez: la ronda puede descubrir que gira al revés
            cuerpo = sin_prefijos(invertir(raiz) if c["reves"] else raiz)
        except (ET.ParseError, ValueError, StopIteration):
            return self.send_error(400)
        if not self.headers.get("X-Ronda") and re.search("<(ContinuousMove|RelativeMove|AbsoluteMove|GotoPreset)", cuerpo):
            manual[self.server.server_port] = time.time()
        if c["dvrip"]:
            return self.por_dvrip(c, cuerpo)
        pedido = Request(f"http://{os.environ[c['host']]}:{c['onvif']}{self.path}", cuerpo.encode(),
                         {"Content-Type": "application/soap+xml; charset=utf-8"})
        try:
            with urlopen(pedido, timeout=10) as r:
                codigo, texto = r.status, r.read()
        except HTTPError as x:
            codigo, texto = x.code, x.read()
        except OSError:
            return self.send_error(502)
        texto = re.sub(rb"http://[^/:<]+(:\d+)?/onvif/", b"http://" + self.headers["Host"].encode() + b"/onvif/", texto)
        self.send_response(codigo)
        self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(texto)))
        self.end_headers()
        self.wfile.write(texto)

    def por_dvrip(self, c, cuerpo):
        """Para las que no hablan ONVIF: la misma orden, en su idioma."""
        que = dvrip.traducir(cuerpo)
        if not que:
            return self.send_error(400)
        try:
            with dvrip.Sesion(os.environ[c["host"]], os.environ[c["usuario"]] if c.get("usuario") else "admin", os.environ[c["clave"]]) as s:
                s.mover(*que)
        except (OSError, ValueError):
            return self.send_error(502)
        b = f"<PresetToken>{que[1]}</PresetToken>".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


def probar():
    x = f'<e:Envelope xmlns:e="{SOAP}"><e:Body><a:M xmlns:a="urn:a"><a:V><b:P xmlns:b="urn:b" x="1"/></a:V></a:M></e:Body></e:Envelope>'
    assert sin_prefijos(ET.fromstring(x)) == f'<s:Envelope xmlns:s="{SOAP}"><s:Body><M xmlns="urn:a"><V><P xmlns="urn:b" x="1"></P></V></M></s:Body></s:Envelope>'
    m = '<{0} xmlns="http://www.onvif.org/ver20/ptz/wsdl"><PanTilt xmlns="http://www.onvif.org/ver10/schema" x="0.5" y="0.2"/></{0}>'
    x = lambda n: invertir(ET.fromstring("<a>" + m.format(n) + "</a>"))[0][0].attrib
    assert x("ContinuousMove") == {"x": "-0.5", "y": "0.2"} and x("AbsoluteMove")["x"] == "0.5"


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        probar()
    else:
        for puerto in [c["puerto"] for c in camaras.cargar().values() if c.get("puerto")]:
            threading.Thread(target=ThreadingHTTPServer(("", puerto), Puente).serve_forever).start()
