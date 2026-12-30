// Lo que comparten las páginas en vivo.
export const espera = (ms) => new Promise((r) => setTimeout(r, ms));
export const visible = () => document.visibilityState === "visible";
const NOMBRES = { person: ["persona", "personas"], "person-verified": ["persona", "personas"], car: ["auto", "autos"], dog: ["perro", "perros"], cat: ["gato", "gatos"], bicycle: ["bicicleta", "bicicletas"], motorcycle: ["moto", "motos"], bus: ["colectivo", "colectivos"], truck: ["camión", "camiones"], bird: ["pájaro", "pájaros"], backpack: ["mochila", "mochilas"], handbag: ["cartera", "carteras"], suitcase: ["valija", "valijas"] };

const en = (o) => o.lugar ? ` en ${o.lugar}` : "";

/** Cómo se llama algo que se ve, con el nombre de la persona si se la reconoció, y en qué lugar pintado del piso está. */
export const nombrar = (o) => (o.nombre ? o.nombre.replaceAll("_", " ") : (NOMBRES[o.label] || [o.label])[0]) + en(o);

/** Lo que ve una cámara ahora, en una frase. */
export function frase(c) {
  if (!c.bien) return c.hora ? `Sin imagen desde las ${new Date(c.hora * 1000).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}.` : "Desconectada.";
  const cuenta = {};
  for (const o of c.objetos) { const [uno, varios] = NOMBRES[o.label] || [o.label, o.label], c = cuenta[uno + en(o)] ||= { n: 0, uno, varios, donde: en(o), quienes: [] }; c.n++; if (o.nombre) c.quienes.push(o.nombre.replaceAll("_", " ")) }
  const partes = Object.values(cuenta).map(({ n, uno, varios, donde, quienes }) => `${n} ${n > 1 ? varios : uno}${quienes.length ? ` (parece ${quienes.join(" y ")})` : ""}${donde}`);
  return partes.length ? `Ahora ve ${partes.join(", ")}.` : "Ahora no ve a nadie.";
}

/** Cómo está la casa, en un título. */
export function casa(camaras) {
  const andan = camaras.filter((c) => c.bien), con = andan.filter((c) => c.objetos.some((o) => o.label.startsWith("person")));
  if (!andan.length) return "No hay imagen de ninguna cámara";
  return con.length ? `Hay gente en ${con.map((c) => c.titulo).join(" y ")}` : "No se ve a nadie";
}

/** Cambia el texto solo si es otro: así el lector de pantalla no repite. */
export const poner = (e, texto) => { if (e.textContent !== texto) e.textContent = texto };

export async function datos() {
  const r = await fetch("/datos");
  if (r.status === 401) location.reload(); // se venció la sesión
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

/** Trae la última foto de la cámara. Falla si no llega. sirve: si todavía hay que mostrarla. */
export async function foto(img, camara, alto, sirve = () => true) {
  const nueva = new Image();
  nueva.src = `/api/${encodeURIComponent(camara)}/latest.jpg?h=${alto}&t=${Date.now()}`;
  await nueva.decode();
  if (sirve()) img.src = nueva.src;
}
