// Página "Cámaras que giran": imagen del entorno, adónde apunta o qué áreas recorre, y estado de la cámara.
import { $, crear, decir, editor, pedir } from "/avisos/areas.js";
let datos = {};
const ruta = "/avisos/rondas", ed = editor({ nombre: "Área", un: "un área", extra: () => (!datos.quieta && datos.paradas) || [] });

// Quieta: un recuadro del tamaño de lo que ve la cámara, que se lleva adonde tiene que mirar.
const vista = crear("div", "zona vista");
vista.setAttribute("aria-hidden", "true");
let casa = { x: .5, y: .5 }, movida = false, agarre = null;
const ancho = (y) => { // mirando hacia abajo, la misma vista abarca más a lo ancho
  const f = datos.vista.filas, i = f.findIndex(([h]) => h >= y);
  if (i < 1) return datos.vista.ancho * (i ? f.at(-1) : f[0])[1];
  const [[a, ka], [b, kb]] = [f[i - 1], f[i]];
  return datos.vista.ancho * (ka + (kb - ka) * (y - a) / (b - a));
};
function poner(x, y, tocada = true) {
  const { alto } = datos.vista, entre = (v, m) => Math.min(Math.max(v, m / 2), 1 - m / 2);
  casa = { x: entre(x, datos.vista.ancho), y: entre(y, alto) };
  const w = ancho(casa.y), izquierda = Math.max(casa.x - w / 2, 0);
  Object.assign(vista.style, { left: `${izquierda * 100}%`, width: `${(Math.min(casa.x + w / 2, 1) - izquierda) * 100}%`, top: `${(casa.y - alto / 2) * 100}%`, height: `${alto * 100}%` });
  movida = tocada;
}
const numeros = () => { $("x").value = Math.round(casa.x * 100); $("y").value = Math.round(casa.y * 100) };
const donde = (e) => { const c = $("lienzo").getBoundingClientRect(); return [(e.clientX - c.left) / c.width, (e.clientY - c.top) / c.height] };
vista.onpointerdown = (e) => { e.preventDefault(); vista.setPointerCapture(e.pointerId); const [x, y] = donde(e); agarre = [casa.x - x, casa.y - y] };
vista.onpointermove = (e) => { if (!agarre) return; const [x, y] = donde(e); poner(x + agarre[0], y + agarre[1]); numeros() };
vista.onpointerup = vista.onpointercancel = () => { agarre = null };
$("lienzo").addEventListener("click", (e) => { if (datos.quieta && datos.vista && e.target !== vista) { poner(...donde(e)); numeros() } });
$("x").oninput = $("y").oninput = () => { if ($("x").value && $("y").value) poner($("x").value / 100, $("y").value / 100) };
const centrar = () => { if (datos.quieta && !movida) $("entorno").scrollLeft = casa.x * $("lienzo").offsetWidth - $("entorno").clientWidth / 2 };
$("imagen").onload = centrar; // recién ahí se sabe el ancho
$("apuntar").onclick = async () => {
  try { await pedir(ruta, { accion: "apuntar", ...casa }); movida = false; numeros(); decir("Listo. La cámara va para ahí. Arriba dice cuando llegó.") } catch (e) { decir(e.message, true) }
};

function mostrar() {
  for (const o of $("momento").options) o.disabled = !!o.value && !datos.cambios.find((c) => c.momento === o.value).hay;
  if ($("momento").selectedOptions[0].disabled) $("momento").value = "";
  const m = $("momento").value, v = m ? datos.cambios.find((c) => c.momento === m).hora : datos.sacada;
  const src = `/avisos/rondas/imagen?camara=${$("camara").value}&momento=${m}&v=${v}`;
  if (datos.sacada && $("imagen").getAttribute("src") !== src) $("imagen").src = src;
}

async function cargar(todo = false) {
  const camara = $("camara").value, d = await pedir(`${ruta}/datos?camara=${camara}`);
  if (camara !== $("camara").value) return;
  const nueva = todo || d.sacada !== datos.sacada;
  datos = d;
  const texto = d.pedida ? "Esperando a la cámara para sacar la imagen." : d.estado || "Sin novedades.";
  if ($("estado").textContent !== texto) $("estado").textContent = texto;
  $("lugar").hidden = !d.quieta || !d.vista;
  $("patrulla").hidden = d.quieta;
  $("ver").href = `/camara?c=${encodeURIComponent(camara)}`;
  if (d.quieta && d.vista) {
    if (todo || !vista.isConnected) { $("lienzo").append(vista); poner(d.casa.x, d.casa.y, false); numeros() }
    if (todo) centrar();
  } else vista.remove();
  $("paradas").textContent = d.quieta ? (d.vista ? "" : "Primero hay que sacar la imagen del entorno.") : d.paradas.length ? `El recorrido tiene ${d.paradas.length} ${d.paradas.length === 1 ? "parada" : "paradas"}.` : "No hay recorrido.";
  if (nueva) {
    $("entorno").hidden = !d.sacada;
    $("dibujar").hidden = !d.sacada || d.quieta;
    if (!todo && d.sacada) decir("La imagen del entorno está lista.");
  }
  mostrar();
  const lineas = d.cambios.map((c) => `${c.titulo}: ${c.hora ? `${new Date(c.hora * 1000).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short", hourCycle: "h23" })}. ${c.texto}` : "todavía no la sacó."}`);
  if (lineas.join() !== [...$("cambios").children].map((e) => e.textContent).join()) $("cambios").replaceChildren(...lineas.map((l) => crear("li", "", l)));
  if (todo) ed.poner((d.quieta ? [] : d.areas).map((a) => ({ arriba: 0, abajo: 1, ...a })));
  else ed.pintar();
}

$("sacar").onclick = async () => {
  try { await pedir(ruta, { accion: "panorama" }); decir("La cámara va a dar la vuelta para sacar la imagen. Te aviso acá cuando esté."); await cargar() } catch (e) { decir(e.message, true) }
};
$("guardar").onclick = async () => {
  try {
    await pedir(ruta, { accion: "areas", areas: JSON.stringify(ed.areas) });
    ed.sinGuardar = false;
    decir("Áreas guardadas. La cámara calcula el recorrido y arranca.");
    setTimeout(() => cargar().catch(() => {}), 3000);
  } catch (e) { decir(`No se guardó. ${e.message}`, true) }
};
$("camara").onchange = () => { if (ed.sinGuardar || movida) decir("Los cambios sin guardar de la otra cámara se perdieron.", true); else decir(""); cargar(true).catch((e) => decir(e.message, true)) };
$("momento").onchange = mostrar;

cargar(true).catch((e) => decir(e.message, true));
setInterval(() => cargar().catch(() => {}), 4000);
