// Página "Zonas": en qué partes de la imagen una persona merece un aviso.
import { $, decir, editor, pedir } from "/avisos/areas.js";
const ruta = "/avisos/zonas", ed = editor({ nombre: "Zona", un: "una zona", tipos: [["solo", "Avisar solo si pisa acá"], ["nunca", "No avisar si pisa acá"], ["buscar", "No cambiar los avisos: solo para buscar movimiento"]] });
let gente = [];

async function cargar(todo = false) {
  const camara = $("camara").value, d = await pedir(`${ruta}/datos?camara=${camara}`);
  if (camara !== $("camara").value) return;
  gente = d.gente;
  const n = (x) => Math.round(x * 100), texto = gente.length ? `Ahora se ve ${gente.length === 1 ? "una persona" : `${gente.length} personas`}: ${gente.map(([x, y]) => `a lo ancho en ${n(x)}, en altura en ${n(y)}`).join("; ")}.` : "Ahora no se ve a nadie en esta cámara. Si alguien se para en el lugar, podés marcarlo con un botón.";
  if ($("gente").textContent !== texto) $("gente").textContent = texto;
  $("aca").disabled = !gente.length;
  if (!todo) return;
  $("dos").hidden = !d.dos;
  $("sin").hidden = d.hay;
  $("entorno").hidden = $("dibujar").hidden = !d.hay;
  if (d.hay) $("imagen").src = d.gira ? `/avisos/rondas/imagen?camara=${camara}` : `/api/${camara}/latest.jpg?h=720&t=${Date.now()}`;
  ed.poner(d.zonas);
}

$("aca").onclick = () => {
  const [x, y] = gente[0], e = (v) => Math.min(Math.max(v, 0), 1);
  ed.sumar(e(x - .08), e(x + .08), e(y - .15), e(y + .15));
};
$("guardar").onclick = async () => {
  try { await pedir(ruta, { zonas: JSON.stringify(ed.areas) }); ed.sinGuardar = false; decir(ed.areas.length ? "Zonas guardadas. Valen desde ahora." : "Guardado. Sin zonas, se avisa de cualquier parte.") } catch (e) { decir(`No se guardó. ${e.message}`, true) }
};
$("camara").onchange = () => { decir(ed.sinGuardar ? "Los cambios sin guardar de la otra cámara se perdieron." : "", ed.sinGuardar); cargar(true).catch((e) => decir(e.message, true)) };
cargar(true).catch((e) => decir(e.message, true));
setInterval(() => cargar().catch(() => {}), 2000);
