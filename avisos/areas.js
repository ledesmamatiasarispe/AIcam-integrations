// Áreas sobre una imagen: se dibujan o se escriben con números. Lo usan Rondas y Zonas.
// nombre: cómo se llama cada una ("Área"). un: "un área". tipos: [[valor, texto]] si además hay que elegir de qué tipo es. extra: otros recuadros para mostrar.
export const $ = (id) => document.getElementById(id);
export const crear = (tipo, clase, texto = "") => { const e = document.createElement(tipo); e.className = clase; e.textContent = texto; return e };
export const decir = (texto, mal = false) => { $("mensaje").textContent = texto; $("mensaje").classList.toggle("mal", mal) };
export const pedir = async (ruta, cuerpo) => {
  const r = await fetch(ruta, cuerpo && { method: "POST", body: new URLSearchParams({ camara: $("camara").value, ...cuerpo }) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || (r.status === 401 || r.status === 403 ? "Volvé a ingresar a las cámaras." : `Error ${r.status}.`));
  return d;
};
const ubicar = (e, ...medidas) => ["left", "width", "top", "height"].forEach((k, i) => e.style[k] = `${medidas[i] * 100}%`);

export function editor({ nombre, un, tipos, extra = () => [] }) {
  const s = { areas: [], sinGuardar: false, pintar, sumar: (...m) => { sumar(...m); enfocar() }, poner(areas) { s.areas = areas; s.sinGuardar = false; listar(); pintar() } };
  const la = un.startsWith("una") ? "la" : "el", cual = un.split(" ")[1];

  function pintar() {
    $("lienzo").querySelectorAll(".zona:not(.vista), .parada").forEach((e) => e.remove());
    const poner = (clase, desde, ancho, arriba, alto, texto) => {
      const e = crear("div", clase);
      e.setAttribute("aria-hidden", "true");
      ubicar(e, desde, ancho, arriba, alto);
      if (texto) e.append(crear("span", "", texto));
      $("lienzo").append(e);
    };
    for (const a of s.areas) if (a.hasta > a.desde && a.abajo > a.arriba) poner("zona", a.desde, a.hasta - a.desde, a.arriba, a.abajo - a.arriba, a.nombre);
    if (!s.sinGuardar) for (const p of extra()) poner("parada", ...p);
  }
  function cambiar() { s.sinGuardar = true; pintar() }
  function listar() {
    $("vacio").hidden = s.areas.length > 0;
    $("areas").replaceChildren(...s.areas.map((a, i) => {
      const li = crear("li", ""), grupo = crear("fieldset", "fila");
      grupo.append(crear("legend", "", `${nombre} ${i + 1}`));
      const campo = (texto, e, alCambiar) => { const l = crear("label", "horas", texto); e.oninput = () => { alCambiar(e); cambiar() }; l.append(e); grupo.append(l) };
      const entrada = (tipo, valor, mas) => Object.assign(document.createElement("input"), { type: tipo, ...mas, value: valor });
      campo("Nombre", entrada("text", a.nombre, { maxLength: 40 }), (e) => a.nombre = e.value);
      if (tipos) {
        const e = document.createElement("select");
        e.append(...tipos.map(([v, t]) => new Option(t, v, false, v === a.tipo)));
        campo("Qué hacer", e, () => a.tipo = e.value);
      }
      for (const [k, texto] of [["desde", "Izquierda"], ["hasta", "Derecha"], ["arriba", "Arriba"], ["abajo", "Abajo"]])
        campo(texto, entrada("number", Math.round(a[k] * 100), { min: 0, max: 100, step: 1 }), (e) => a[k] = e.value / 100);
      const b = crear("button", "segundo", `Quitar ${la} ${cual} ${i + 1}`);
      b.onclick = () => { s.areas.splice(i, 1); listar(); cambiar(); decir(`Quité ${la} ${cual}. Falta guardar.`); $("agregar").focus() };
      grupo.append(b); li.append(grupo);
      return li;
    }));
  }
  function sumar(desde, hasta, arriba, abajo) {
    s.areas.push({ nombre: `${nombre} ${s.areas.length + 1}`, desde, hasta, arriba, abajo, ...(tipos && { tipo: tipos[0][0] }) });
    listar(); cambiar();
    const n = (x) => Math.round(x * 100);
    decir(`Agregué ${un}: a lo ancho de ${n(desde)} a ${n(hasta)}, en altura de ${n(arriba)} a ${n(abajo)}. Falta guardar.`);
  }
  const enfocar = () => $("areas").lastElementChild.querySelector("input").focus();
  $("agregar").onclick = () => { sumar(0, 0.1, 0, 1); enfocar() };
  const modo = (si) => { $("dibujar").setAttribute("aria-pressed", si); $("lienzo").classList.toggle("dibujando", si) };
  $("dibujar").onclick = () => modo($("dibujar").getAttribute("aria-pressed") !== "true");
  let inicio = null, borrador = null;
  const lugar = (e) => {
    const c = $("lienzo").getBoundingClientRect(), entre = (v) => Math.min(Math.max(v, 0), 1);
    return [entre((e.clientX - c.left) / c.width), entre((e.clientY - c.top) / c.height)];
  };
  const marcado = (e) => { const [x, y] = lugar(e), [a, b] = inicio; return [Math.min(x, a), Math.max(x, a), Math.min(y, b), Math.max(y, b)] };
  $("lienzo").onpointerdown = (e) => {
    if (!$("lienzo").classList.contains("dibujando")) return;
    e.preventDefault();
    $("lienzo").setPointerCapture(e.pointerId);
    inicio = lugar(e); borrador = crear("div", "zona"); ubicar(borrador, inicio[0], 0, inicio[1], 0); $("lienzo").append(borrador);
  };
  $("lienzo").onpointermove = (e) => {
    if (!inicio) return;
    const [x0, x1, y0, y1] = marcado(e);
    ubicar(borrador, x0, x1 - x0, y0, y1 - y0);
  };
  $("lienzo").onpointerup = (e) => {
    if (!inicio) return;
    const m = marcado(e);
    inicio = null; borrador.remove(); modo(false);
    if (m[1] - m[0] >= 0.01 && m[3] - m[2] >= 0.02) sumar(...m); else decir("Quedó muy chica. Probá de nuevo.", true);
  };
  $("lienzo").onpointercancel = () => { inicio = null; borrador?.remove() };
  addEventListener("beforeunload", (e) => { if (s.sinGuardar) e.preventDefault() });
  return s;
}
