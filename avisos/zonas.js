// Página "Lugares del piso": se pinta sobre la imagen qué es cada parte, como en un programa de dibujo. Todo se puede hacer también sin dibujar.
import { $, crear, decir, pedir } from "/avisos/areas.js";
const ruta = "/avisos/zonas", W = $("capa").width, H = $("capa").height, LETRAS = "ABCDEFGHIJKL", DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
const ZONAS = [["arriba a la izquierda", "arriba en el centro", "arriba a la derecha"], ["a la izquierda", "en el centro", "a la derecha"], ["abajo a la izquierda", "abajo en el centro", "abajo a la derecha"]];
let celdas = Array(W * H).fill("."), lugares = [], colores = {}, reglas = {}, demoras = {}, niveles = {}, voces = {}, modos = {}, porRegla = {}, elegido = "A", pasos = [], sinGuardar = false, gente = [], vista = "", pedido = 0, giro = 0; // giro: cuántas columnas se corrió la imagen del entorno. Acá todo está como se ve; se deshace al guardar
const de = (id) => lugares.find((p) => p.id === id), entre = (v) => Math.min(Math.max(v, 0), 1), n100 = (x) => Math.round(x * 100);
const rodar = (a, n) => a.map((_, k) => a[Math.floor(k / W) * W + (k % W + n + W) % W]), visto = (x) => (entre(x) - giro / W + 1) % 1;
const en = (x, y) => Math.min(Math.floor(y * H), H - 1) * W + Math.min(Math.floor(x * W), W - 1);

function mostrar() {
  const c = $("capa").getContext("2d"), img = c.createImageData(W, H), suma = {};
  celdas.forEach((id, k) => {
    const p = de(id);
    if (!p) return;
    const hex = parseInt(colores[p.color].slice(1), 16);
    img.data.set([hex >> 16, hex >> 8 & 255, hex & 255, 115], k * 4);
    const s = suma[id] ||= { n: 0, x: 0, y: 0, partes: {} }, x = k % W, y = Math.floor(k / W), donde = ZONAS[Math.floor(y * 3 / H)][Math.floor(x * 3 / W)];
    s.n++; s.x += x; s.y += y; s.partes[donde] = (s.partes[donde] || 0) + 1;
  });
  c.putImageData(img, 0, 0);
  $("lienzo").querySelectorAll(".rotulo").forEach((e) => e.remove());
  const lineas = [];
  for (const p of lugares) { // el nombre va escrito encima: que no dependa del color
    const s = suma[p.id];
    if (!s) continue;
    const e = crear("span", "rotulo", p.nombre);
    e.setAttribute("aria-hidden", "true");
    e.style.left = `${s.x / s.n / W * 100}%`; e.style.top = `${s.y / s.n / H * 100}%`;
    $("lienzo").append(e);
    const partes = Object.entries(s.partes).filter(([, n]) => n > s.n * .08).sort((a, b) => b[1] - a[1]).map(([t]) => t);
    lineas.push(`${p.nombre}, en ${p.color}: ${Math.max(n100(s.n / (W * H)), 1)} % de la imagen, ${partes.join(", ")}.`);
  }
  if (!lineas.length) lineas.push("Todavía no hay nada pintado en esta cámara.");
  if ([...$("resumen").children].map((e) => e.textContent).join() !== lineas.join()) $("resumen").replaceChildren(...lineas.map((t) => crear("li", "", t)));
  $("deshacer").disabled = !pasos.length;
  decirGente();
}

function decirGente() {
  const texto = gente.length ? `Ahora se ve ${gente.length === 1 ? "una persona" : `${gente.length} personas`}: ${gente.map(([x, y]) => `pisa en ${de(celdas[en(visto(x), entre(y))])?.nombre || "una parte sin pintar"}, a lo ancho en ${n100(visto(x))}, en altura en ${n100(y)}`).join("; ")}.` : "Ahora no se ve a nadie en esta cámara.";
  if ($("gente").textContent !== texto) $("gente").textContent = texto;
  $("aca").disabled = !gente.length;
}

function paleta() {
  if (elegido !== "." && !de(elegido)) elegido = lugares[0]?.id || ".";
  $("paleta").replaceChildren(...[...lugares, { id: ".", nombre: "Borrador" }].map((p) => {
    const b = crear("button", "segundo"), m = crear("span", "muestra");
    if (p.color) m.style.background = colores[p.color]; else m.hidden = true;
    b.type = "button"; b.append(m, p.nombre); b.setAttribute("aria-pressed", p.id === elegido);
    b.onclick = () => { elegido = p.id; paleta(); [...$("paleta").children].find((e) => e.getAttribute("aria-pressed") === "true").focus() };
    return b;
  }));
}

const guardarPaso = () => { pasos.push(celdas.slice()); if (pasos.length > 30) pasos.shift(); sinGuardar = true };
const nombre = () => elegido === "." ? "Borrado" : `Pintado como ${de(elegido).nombre}`;

function rectangulo(x0, x1, y0, y1) {
  guardarPaso();
  for (let y = Math.floor(y0 * H); y < Math.ceil(y1 * H); y++) celdas.fill(elegido, y * W + Math.floor(x0 * W), y * W + Math.ceil(x1 * W));
  mostrar();
  decir(`${nombre()}, a lo ancho de ${n100(x0)} a ${n100(x1)}, en altura de ${n100(y0)} a ${n100(y1)}. Falta guardar.`);
}

function llenar(k) {
  const viejo = celdas[k];
  if (viejo === elegido) return;
  guardarPaso();
  const van = [k];
  celdas[k] = elegido;
  while (van.length) {
    const q = van.pop(), x = q % W;
    for (const v of [x > 0 && q - 1, x < W - 1 && q + 1, q >= W && q - W, q < W * (H - 1) && q + W]) if (v !== false && celdas[v] === viejo) { celdas[v] = elegido; van.push(v) }
  }
}

// ——— con el dedo o el mouse
let ultimo = null;
const lugar = (e) => { const c = $("lienzo").getBoundingClientRect(); return [e.clientX - c.left, e.clientY - c.top, c.width, c.height] };
function pincelada([ax, ay], [bx, by, an, al]) { // en puntos de la pantalla: así el pincel es redondo también en la imagen del entorno, que es más ancha
  const r = Math.max(+$("grosor").value * al / 90, al / H / 2 + .1), saltos = Math.ceil(Math.hypot(bx - ax, by - ay) / Math.max(r / 2, 1)) || 1;
  for (let i = 0; i <= saltos; i++) {
    const x = ax + (bx - ax) * i / saltos, y = ay + (by - ay) * i / saltos;
    for (let f = Math.max(Math.floor((y - r) / al * H), 0); f <= Math.min((y + r) / al * H, H - 1); f++)
      for (let c = Math.max(Math.floor((x - r) / an * W), 0); c <= Math.min((x + r) / an * W, W - 1); c++)
        if (Math.hypot((c + .5) * an / W - x, (f + .5) * al / H - y) <= r) celdas[f * W + c] = elegido;
  }
}
$("lienzo").onpointerdown = (e) => {
  if (!$("lienzo").classList.contains("dibujando") || e.button) return;
  e.preventDefault();
  const p = lugar(e);
  if ($("herramienta").value === "balde") llenar(en(entre(p[0] / p[2]), entre(p[1] / p[3])));
  else { $("lienzo").setPointerCapture(e.pointerId); guardarPaso(); ultimo = p; pincelada(p, p) }
  mostrar();
};
$("lienzo").onpointermove = (e) => { if (ultimo) { const p = lugar(e); pincelada(ultimo, p); ultimo = p; mostrar() } };
$("lienzo").onpointerup = $("lienzo").onpointercancel = () => { ultimo = null };
$("pintar").onclick = () => $("pintar").setAttribute("aria-pressed", $("lienzo").classList.toggle("dibujando"));
$("deshacer").onclick = () => { celdas = pasos.pop(); sinGuardar = true; mostrar(); decir("Deshice el último cambio."); if ($("deshacer").disabled) $("pintar").focus() };
$("limpiar").onclick = () => { guardarPaso(); celdas.fill("."); mostrar(); decir("Despinté todo en esta cámara. Se puede deshacer. Falta guardar.") };

// ——— girar la imagen del entorno: la foto da la vuelta entera, y se ven dos copias para que no quede un hueco
const otra = crear("img", "copia");
otra.alt = "";
$("imagen").after(otra);
const correr = () => { $("imagen").style.transform = `translateX(${-giro / W * 100}%)`; otra.style.transform = `translateX(${(1 - giro / W) * 100}%)` };
function girar(n, para) {
  celdas = rodar(celdas, n); pasos = pasos.map((p) => rodar(p, n)); giro = (giro + n + W) % W;
  localStorage.setItem(`giro-${vista}`, giro);
  correr(); mostrar();
  decir(`Giré la imagen un octavo hacia la ${para}. Lo pintado se corrió con ella.`);
}
$("izquierda").onclick = () => girar(-W / 8, "izquierda");
$("derecha").onclick = () => girar(W / 8, "derecha");

// ——— sin dibujar
$("llenar").onclick = () => {
  const [a, b, c, d] = ["desde", "hasta", "arriba", "abajo"].map((k) => $(k).valueAsNumber / 100);
  if (!(a >= 0 && a < b && b <= 1 && c >= 0 && c < d && d <= 1)) return decir("Izquierda tiene que ser menor que derecha, y arriba menor que abajo, entre 0 y 100.", true);
  rectangulo(a, b, c, d);
};
$("aca").onclick = () => { const x = visto(gente[0][0]), y = gente[0][1]; rectangulo(entre(x - .08), entre(x + .08), entre(y - .08), entre(y + .08)) };

// ——— los lugares
function listar() {
  $("agregar").disabled = lugares.length >= LETRAS.length;
  $("lugares").replaceChildren(...lugares.map((p) => {
    const li = crear("li", ""), grupo = crear("fieldset", "fila"), titulo = crear("legend", "", p.nombre);
    grupo.append(titulo);
    const campo = (texto, e, clave, alCambiar = () => {}) => { const l = crear("label", "horas", texto); e.oninput = () => { p[clave] = e.value; sinGuardar = true; alCambiar(); paleta(); mostrar() }; l.append(e); return l };
    const entrada = (tipo, valor, mas) => Object.assign(document.createElement("input"), { type: tipo, ...mas, value: valor });
    const lista = (opciones, valor) => { const e = document.createElement("select"); e.append(...opciones.map(([v, t]) => new Option(t, v, false, v === valor))); return e };
    const horario = crear("div", "horario");
    const verHorario = () => { horario.hidden = p.regla !== "horario" };
    grupo.append(campo("Nombre", entrada("text", p.nombre, { maxLength: 40 }), "nombre", () => { titulo.textContent = p.nombre }), campo("Color", lista(Object.keys(colores).map((c) => [c, c]), p.color), "color"),
      campo("Cuándo puede haber gente", lista(Object.entries(reglas), p.regla), "regla", () => { verHorario(); Object.assign(p, porRegla[p.regla]); enCasa.value = p.casa; enAfuera.value = p.afuera }));
    const enCasa = lista(Object.entries(modos), p.casa), enAfuera = lista(Object.entries(modos), p.afuera);
    const casilla = (texto, de, clave) => {
      const l = crear("label", "llave"), e = Object.assign(document.createElement("input"), { type: "checkbox", checked: de[clave] });
      e.onchange = () => { de[clave] = e.checked; sinGuardar = true };
      l.append(e, texto);
      return l;
    };
    horario.append(...DIAS.map((d, i) => casilla(d, p.dias, i)), campo("Desde", entrada("time", p.desde), "desde"), campo("Hasta", entrada("time", p.hasta), "hasta"));
    verHorario();
    const b = crear("button", "segundo", "Quitar");
    b.append(crear("span", "oculto", ` ${p.nombre}`));
    b.onclick = () => { lugares = lugares.filter((q) => q !== p); pasos = []; celdas = celdas.map((c) => c === p.id ? "." : c); sinGuardar = true; paleta(); listar(); mostrar(); decir(`Quité ${p.nombre}. Al guardar se despinta en todas las cámaras.`); $("agregar").focus() };
    grupo.append(horario, campo("Con el modo «Estoy en casa»", enCasa, "casa"), campo("Con el modo «Me voy»", enAfuera, "afuera"), campo("Avisar si alguien se queda más de", lista(Object.entries(demoras), String(p.demora)), "demora"), campo("Avisar si un auto o una moto se detiene más de", lista(Object.entries(demoras), String(p.autos)), "autos"),
      casilla("No avisar por caras conocidas", p, "conocidos"), campo("Nivel de alerta", lista(Object.entries(niveles), p.nivel), "nivel"), campo("Advertencia por el parlante", lista(Object.entries(voces), p.voz), "voz"), b); li.append(grupo);
    return li;
  }));
}
$("agregar").onclick = () => {
  const id = [...LETRAS].find((l) => !de(l)), usados = lugares.map((p) => p.color);
  lugares.push({ id, nombre: `Lugar ${lugares.length + 1}`, color: Object.keys(colores).find((c) => !usados.includes(c)) || "azul", regla: "horario", dias: Array(7).fill(true), desde: "08:00", hasta: "20:00", demora: 0, autos: 0, conocidos: false, nivel: "fuerte", voz: "", ...porRegla.horario });
  elegido = id; sinGuardar = true; paleta(); listar();
  decir("Agregué un lugar, y quedó elegido para pintar. Ponele nombre.");
  const e = $("lugares").lastElementChild.querySelector("input");
  e.focus(); e.select();
};

$("guardar").onclick = async () => {
  const pintura = rodar(celdas, -giro).join("").replace(/(.)\1*/g, (t, c) => c + t.length);
  try { await pedir(ruta, { lugares: JSON.stringify(lugares), pintura }); sinGuardar = false; decir("Guardado. En unos segundos empieza a valer.") } catch (e) { decir(`No se guardó. ${e.message}`, true) }
};

async function cargar(todo = false) {
  const camara = $("camara").value, este = todo ? ++pedido : pedido, d = await pedir(`${ruta}/datos?camara=${camara}`);
  if (camara !== $("camara").value || este !== pedido || !todo && vista !== camara) return;
  gente = d.gente;
  if (!todo) return decirGente();
  ({ lugares, colores, reglas, demoras, niveles, voces, modos, porRegla } = d);
  giro = d.gira ? (Number(localStorage.getItem(`giro-${camara}`) ?? Math.round((d.casa - .5) * W)) + W) % W : 0; // de entrada, en el centro queda adonde apunta la cámara
  celdas = rodar([...d.pintura.replace(/(.)(\d+)/g, (_, c, n) => c.repeat(n))], giro);
  pasos = []; sinGuardar = false; vista = camara;
  $("dos").hidden = !d.dos;
  $("sin").hidden = d.hay; $("taller").hidden = !d.hay;
  $("lienzo").classList.toggle("entera", !d.gira);
  $("girar").hidden = otra.hidden = !d.gira;
  if (d.hay) $("imagen").src = otra.src = d.gira ? `/avisos/rondas/imagen?camara=${camara}` : `/api/${camara}/latest.jpg?h=720&t=${Date.now()}`;
  correr(); paleta(); listar(); mostrar();
  if (d.gira) $("imagen").decode().catch(() => {}).then(() => { $("entorno").scrollLeft = ($("entorno").scrollWidth - $("entorno").clientWidth) / 2 });
}
$("camara").onchange = () => {
  if (sinGuardar && !confirm("Hay cambios sin guardar. ¿Cambiar de cámara y perderlos?")) { $("camara").value = vista; return }
  decir(""); cargar(true).catch((e) => decir(e.message, true));
};
addEventListener("beforeunload", (e) => { if (sinGuardar) e.preventDefault() });
cargar(true).catch((e) => decir(e.message, true));
setInterval(() => cargar().catch(() => {}), 2000);
