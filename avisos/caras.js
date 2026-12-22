// Página "Caras": carga y borra personas en Frigate, con la misma sesión del navegador.
const $ = (id) => document.getElementById(id);
const decir = (texto, mal = false) => { $("mensaje").textContent = texto; $("mensaje").classList.toggle("mal", mal) };
const api = async (ruta, opciones = {}) => {
  // Frigate repite sus respuestas durante 5 segundos: sin X-Cache-Bypass la lista sale vieja después de cargar o borrar
  const r = await fetch(`/api/faces${ruta}`, { ...opciones, headers: { "X-CSRF-TOKEN": 1, "X-Cache-Bypass": 1, ...opciones.headers } });
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.message || `error ${r.status}`);
  return datos;
};
const mostrar = (n) => n.replaceAll("_", " ");
const fotos = (n) => `${n} ${n === 1 ? "foto" : "fotos"}`;

async function listar() {
  const { train = [], ...personas } = await api("");
  $("personas").replaceChildren(...Object.entries(personas).sort().map(([nombre, archivos]) => {
    const li = document.createElement("li"), texto = document.createElement("span"), borrar = document.createElement("button");
    li.className = "fila";
    texto.textContent = `${mostrar(nombre)}: ${fotos(archivos.length)}`;
    borrar.className = "segundo";
    borrar.textContent = `Borrar a ${mostrar(nombre)}`;
    borrar.onclick = async () => {
      if (!confirm(`¿Borrar a ${mostrar(nombre)} y todas sus fotos?`)) return;
      try {
        await api(`/${encodeURIComponent(nombre)}/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: archivos }) });
        await listar();
        decir(`Borré a ${mostrar(nombre)}.`);
      } catch (e) { decir(`No se pudo borrar. ${e.message}`, true) }
    };
    li.append(texto, borrar);
    return li;
  }));
  $("vacio").hidden = Object.keys(personas).length > 0;
  $("recortes").textContent = `Hay ${train.length} ${train.length === 1 ? "recorte guardado" : "recortes guardados"} de caras vistas por las cámaras.`;
}

$("cargar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const nombre = $("nombre").value.trim().replace(/\s+/g, "_"), boton = ev.submitter;
  if (nombre.toLowerCase() === "train" || !/^[\p{L}\p{N}_-]+$/u.test(nombre)) return decir("El nombre solo puede tener letras, números y espacios.", true);
  boton.disabled = true;
  let bien = 0;
  const fallas = [];
  for (const archivo of $("fotos").files) {
    decir(`Cargando ${archivo.name}.`);
    const datos = new FormData();
    datos.append("file", archivo);
    try { await api(`/${encodeURIComponent(nombre)}/register`, { method: "POST", body: datos }); bien++ }
    catch { fallas.push(archivo.name) }
  }
  boton.disabled = false;
  await listar().catch(() => {});
  decir(`Cargué ${fotos(bien)} de ${mostrar(nombre)}.` + (fallas.length ? ` No sirvieron: ${fallas.join(", ")}. Tiene que verse una cara de frente.` : ""), fallas.length > 0);
  if (!fallas.length) ev.target.reset();
});
listar().catch((e) => decir(`No se pudo leer la lista. ${e.message}`, true));
