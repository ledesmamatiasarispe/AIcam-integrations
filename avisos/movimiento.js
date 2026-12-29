// Página "Buscar movimiento": marcar el área sobre la imagen, y contar en cada momento si el lugar quedó distinto.
const $ = (id) => document.getElementById(id), LADOS = ["izquierda", "derecha", "arriba", "abajo"], DISTINTO = 0.04;
const marca = document.createElement("div");
marca.className = "zona"; marca.setAttribute("aria-hidden", "true");
const pintar = ([a, b, c, d]) => { Object.assign(marca.style, { left: `${a}%`, width: `${b - a}%`, top: `${c}%`, height: `${d - c}%` }); $("lienzo").append(marca) };
const valores = () => LADOS.map((k) => $(k).valueAsNumber);
const mostrar = () => { const v = valores(); if (v[0] < v[1] && v[2] < v[3]) pintar(v); else marca.remove() };
const preparar = () => {
  $("marcar").hidden = $("parte").value !== "area";
  if (!$("marcar").hidden) $("imagen").src = `/api/${encodeURIComponent($("camara").value)}/latest.jpg?h=720&t=${Date.now()}`;
};
$("camara").onchange = $("parte").onchange = preparar;
LADOS.forEach((k) => $(k).oninput = mostrar);
preparar(); mostrar();

let inicio = null;
const lugar = (e) => { const c = $("lienzo").getBoundingClientRect(), n = (v) => Math.round(Math.min(Math.max(v, 0), 1) * 100); return [n((e.clientX - c.left) / c.width), n((e.clientY - c.top) / c.height)] };
const hasta = (e) => { const [x, y] = lugar(e), [a, b] = inicio; return [Math.min(x, a), Math.max(x, a), Math.min(y, b), Math.max(y, b)] };
$("lienzo").onpointerdown = (e) => { e.preventDefault(); $("lienzo").setPointerCapture(e.pointerId); inicio = lugar(e) };
$("lienzo").onpointermove = (e) => { if (inicio) pintar(hasta(e)) };
$("lienzo").onpointercancel = () => { inicio = null; mostrar() };
$("lienzo").onpointerup = (e) => {
  if (!inicio) return;
  const v = hasta(e);
  inicio = null;
  if (v[1] - v[0] < 1 || v[3] - v[2] < 1) { mostrar(); $("marcada").textContent = "Quedó muy chica. Probá de nuevo."; return }
  LADOS.forEach((k, i) => $(k).value = v[i]);
  mostrar();
  $("marcada").textContent = `Área marcada: a lo ancho de ${v[0]} a ${v[1]}, en altura de ${v[2]} a ${v[3]}. ${$("marcada").dataset.falta || "Falta tocar Buscar."}`;
};

const ratos = $("ratos"), solo = $("solo");
if (solo) {
  solo.onclick = () => { const si = solo.getAttribute("aria-pressed") !== "true"; solo.setAttribute("aria-pressed", si); for (const li of ratos.children) li.hidden = si && li.dataset.distinto === "no" };
  let distintos = 0;
  const todos = [...ratos.children];
  for (const [i, li] of todos.entries()) { // de a uno, para no cargar la PC
    if (i % 10 === 0) $("avance").textContent = `Comparando el antes y el después: ${i} de ${todos.length}.`;
    const p = li.querySelector(".cambio");
    p.removeAttribute("role"); // que el lector no lea cada uno a medida que llega
    try {
      const r = await fetch(`/api/cambio/${ratos.dataset.camara}?${li.dataset.cambio}`);
      if (r.status === 401) location.reload();
      if (!r.ok) { p.textContent = r.status === 404 ? "Todavía no se puede comparar: falta lo grabado antes o después." : "No se pudo comparar."; continue }
      const d = await r.json(), si = d.cambio >= DISTINTO;
      li.dataset.distinto = si ? "si" : "no";
      distintos += si;
      p.textContent = si ? "El lugar quedó distinto: puede que hayan puesto, sacado o corrido algo, o que alguien se haya ido." : "El lugar quedó igual que antes.";
      if (si) p.classList.add("ve");
      const par = document.createElement("p");
      par.className = "par";
      d.fotos.forEach((f, k) => { const m = new Image(); m.src = `data:image/jpeg;base64,${f}`; m.alt = k ? "Después" : "Antes"; par.append(m) });
      p.after(par);
      if (solo.getAttribute("aria-pressed") === "true") li.hidden = !si;
    } catch { p.textContent = "No se pudo comparar." }
  }
  $("avance").textContent = distintos ? `Listo. En ${distintos} de ${todos.length} el lugar quedó distinto.` : "Listo. En ninguno quedó distinto el lugar.";
}
