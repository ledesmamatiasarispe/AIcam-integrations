// Página "Caras": carga y borra personas, y pone nombre a las caras vistas.
const $ = (id) => document.getElementById(id);
const decir = (texto, mal = false) => { $("mensaje").textContent = texto; $("mensaje").classList.toggle("mal", mal) };
const api = async (ruta, datos) => {
  const r = await fetch(`/api/faces${ruta}`, datos === undefined ? {} : { method: "POST", body: datos });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.message || `error ${r.status}`);
  return d;
};
const mostrar = (n) => n.replaceAll("_", " "), fotos = (n) => `${n} ${n === 1 ? "foto" : "fotos"}`;
const crear = (tipo, props = {}, ...hijos) => { const e = Object.assign(document.createElement(tipo), props); e.append(...hijos); return e };
const hacer = (accion, listo) => async () => { try { await accion(); await listar(); decir(listo) } catch (e) { decir(`No se pudo. ${e.message}`, true) } };

const limpio = (texto) => {
  const n = texto.trim().replace(/\s+/g, "_");
  if (n.toLowerCase() !== "train" && /^[\p{L}\p{N}][\p{L}\p{N}_-]*$/u.test(n)) return n;
  decir("El nombre solo puede tener letras, números y espacios.", true);
};
async function nombrar(texto, a) {
  const n = limpio(texto);
  if (!n) return;
  let otras = 0;
  await hacer(async () => { otras = (await api(`/${encodeURIComponent(n)}/es/${a}`, "")).otras }, "")();
  if (!$("mensaje").classList.contains("mal")) decir(`Guardada como ${mostrar(n)}.` + (otras ? ` También le puse el nombre a ${otras} ${otras === 1 ? "detección" : "detecciones"} con la misma cara.` : ""));
}

async function listar() {
  const { train: vistas = [], ...personas } = await api(""), nombres = Object.keys(personas).sort();
  $("personas").replaceChildren(...nombres.map((n) => crear("li", { className: "fila" }, crear("span", { textContent: `${mostrar(n)}: ${fotos(personas[n].length)}` }),
    crear("button", { className: "segundo", textContent: `Borrar a ${mostrar(n)}`, onclick: () => confirm(`¿Borrar a ${mostrar(n)} y todas sus fotos?`) && hacer(() => api(`/${encodeURIComponent(n)}/delete`, JSON.stringify({ ids: personas[n] })), `Borré a ${mostrar(n)}.`)() }))));
  $("conocidas").replaceChildren(...nombres.map((n) => crear("option", { value: mostrar(n) })));
  $("vacio").hidden = nombres.length > 0;
  $("recortes").textContent = vistas.length ? `Hay ${vistas.length} ${vistas.length === 1 ? "cara" : "caras"} sin nombre.${vistas.length > 40 ? " Se muestran las últimas 40." : ""}` : "No hay caras sin nombre.";
  $("sinnombre").replaceChildren(...vistas.slice(-40).reverse().map((a) => {
    const hora = new Date(parseFloat(a) * 1000).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short", hourCycle: "h23" }), id = `es-${a}`;
    const quien = crear("input", { type: "text", id, maxLength: 40, autocomplete: "off" });
    quien.setAttribute("list", "conocidas");
    return crear("li", { className: "fila" }, crear("img", { src: `/api/faces/_sin_nombre/foto/${a}`, alt: "", width: 88, height: 88, loading: "lazy" }), crear("span", { textContent: hora }),
      crear("label", { htmlFor: id, textContent: "Es" }), quien, crear("button", { textContent: "Guardar", ariaLabel: `Guardar el nombre de la cara de ${hora}`, onclick: () => nombrar(quien.value, a) }),
      crear("button", { className: "segundo", textContent: "Borrar", ariaLabel: `Borrar la cara de ${hora}`, onclick: hacer(() => api("/_sin_nombre/delete", JSON.stringify({ ids: [a] })), "Cara borrada.") }));
  }));
}

$("cargar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const nombre = limpio($("nombre").value), boton = ev.submitter;
  if (!nombre) return;
  boton.disabled = true;
  let bien = 0;
  const fallas = [];
  for (const archivo of $("fotos").files) {
    decir(`Cargando ${archivo.name}.`);
    try { await api(`/${encodeURIComponent(nombre)}/register`, archivo); bien++ } catch { fallas.push(archivo.name) }
  }
  boton.disabled = false;
  await listar().catch(() => {});
  decir(`Cargué ${fotos(bien)} de ${mostrar(nombre)}.` + (fallas.length ? ` No sirvieron: ${fallas.join(", ")}. Tiene que verse una cara de frente.` : ""), fallas.length > 0);
  if (!fallas.length) ev.target.reset();
});
listar().catch((e) => decir(`No se pudo leer la lista. ${e.message}`, true));
