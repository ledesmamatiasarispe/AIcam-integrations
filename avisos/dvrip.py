"""Mover las cámaras que no hablan ONVIF y se manejan por el puerto 34567 (Xiongmai, las de la aplicación iCSee)."""
import hashlib, json, re, socket, struct, sys

LETRAS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def huella(clave):
    h = hashlib.md5(clave.encode()).digest()
    return "".join(LETRAS[(h[i] + h[i + 1]) % 62] for i in range(0, 16, 2))


class Sesion:
    def __init__(s, host, usuario, clave, puerto=34567):
        s.con, s.id, s.n = socket.create_connection((host, puerto), 5), 0, 0
        try:
            s.con.settimeout(5)
            r = s.pedir(1000, {"EncryptType": "MD5", "LoginType": "DVRIP-Web", "UserName": usuario, "PassWord": huella(clave)})
            if r.get("Ret") != 100:
                raise PermissionError("la cámara no aceptó el usuario o la clave")
            s.id = int(r["SessionID"], 16)
        except BaseException:
            s.con.close()
            raise

    def __enter__(s):
        return s

    def __exit__(s, *_):
        s.con.close()

    def leer(s, k):
        b = b""
        while len(b) < k:
            d = s.con.recv(k - len(b))
            if not d:
                raise ConnectionError("la cámara cortó")
            b += d
        return b

    def pedir(s, tipo, datos):
        b = json.dumps({**datos, "SessionID": f"0x{s.id:08X}"}).encode() + b"\n\0"
        s.con.sendall(struct.pack("<BBHIIBBHI", 255, 0, 0, s.id, s.n, 0, 0, tipo, len(b)) + b)
        s.n += 1
        while True:
            c = struct.unpack("<BBHIIBBHI", s.leer(20))
            if c[8] > 1 << 20:
                raise ConnectionError("respuesta rara")
            r = s.leer(c[8])
            if c[7] == tipo + 1 or tipo == 1000:  # en el medio puede mandar avisos que nadie pidió
                return json.loads(r.rstrip(b"\0\n ") or b"{}")

    def mover(s, orden, punto=65535, paso=5):
        r = s.pedir(1400, {"Name": "OPPTZControl", "OPPTZControl": {"Command": orden, "Parameter": {
            "AUX": {"Number": 0, "Status": "On"}, "Channel": 0, "MenuOpts": "Enter", "POINT": {"bottom": 0, "left": 0, "right": 0, "top": 0}, "Pattern": "SetBegin", "Preset": punto, "Step": paso, "Tour": 0}}})
        if r.get("Ret") != 100:
            raise OSError(f"la cámara no hizo {orden}: {r.get('Ret')}")


def traducir(cuerpo):
    """(orden, punto) para un pedido ONVIF, o None si no es de movimiento. ContinuousMove trae x e y; el freno es la misma orden con punto -1."""
    if re.search("<ContinuousMove", cuerpo):
        m = re.search("<PanTilt[^>]*>", cuerpo)
        x, y = (float(v[1]) if m and (v := re.search(rf'\b{k}="([^"]*)"', m[0])) else 0 for k in "xy")
        lado, alto = "Left" if x < 0 else "Right" if x else "", "Up" if y > 0 else "Down" if y else ""
        return ("Direction" + lado + alto, 65535) if lado or alto else ("DirectionUp", -1)
    if re.search("<Stop", cuerpo):
        return "DirectionUp", -1
    for op in ("GotoPreset", "SetPreset"):
        if re.search("<" + op, cuerpo) and (m := re.search(r"<PresetToken>(\d+)<", cuerpo)):
            return op, int(m[1])


def probar():
    assert len(huella("x")) == 8 and huella("") == "tlJwpbo6"  # la clave vacía, conocida en estas cámaras
    m = lambda x, y: traducir(f'<ContinuousMove xmlns="u"><Velocity><PanTilt xmlns="v" x="{x}" y="{y}"></PanTilt></Velocity></ContinuousMove>')
    assert m(-.5, 0) == ("DirectionLeft", 65535) and m(.5, "0.0") == ("DirectionRight", 65535) and m(0, 1) == ("DirectionUp", 65535) and m(1, -1) == ("DirectionRightDown", 65535) and m(0, 0)[1] == -1
    assert traducir('<Stop xmlns="u">')[1] == -1 and traducir("<GotoPreset><PresetToken>3</PresetToken>") == ("GotoPreset", 3) and traducir("<GetStatus/>") is None
    print("pruebas bien")


if __name__ == "__main__" and sys.argv[1:] == ["probar"]:
    probar()
