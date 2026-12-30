// Página "Cámaras": cómo está la casa en una frase, y una foto por segundo de cada cámara.
import { casa, datos, espera, foto, frase, nombrar, poner, visible } from "/avisos/comun.js";
const camaras = [...document.querySelectorAll("[data-camara]")], $ = (id) => document.getElementById(id);
// Una por segundo sin esperar a la anterior: por internet cada una tarda más que eso en llegar. Hasta 4 en camino, y la que llega tarde no se muestra.
for (const t of camaras) (async () => {
  let pedida = 0, mostrada = 0, viajan = 0;
  for (;;) {
    if (visible() && viajan < 4) {
      const n = ++pedida;
      viajan++;
      foto(t.querySelector("img"), t.dataset.camara, 270, () => n > mostrada && (mostrada = n)).catch(() => espera(4000)).finally(() => viajan--);
    }
    await espera(1000);
  }
})();
const llave = $("recuadros");
let ultimas = {};
llave.checked = localStorage.getItem("recuadros") === "1"; // cada aparato recuerda lo suyo
llave.onchange = () => { localStorage.setItem("recuadros", llave.checked ? 1 : 0); camaras.forEach(marcar) };
/** Los recuadros sobre la foto. Lo mismo está escrito abajo, en palabras. */
function marcar(t) {
  const c = ultimas[t.dataset.camara];
  t.querySelector(".marcas").replaceChildren(...(llave.checked && c?.bien ? c.objetos : []).map((o) => {
    const e = document.createElement("span"), [x, y, ancho, alto] = o.caja;
    e.className = `recuadro${y < .25 ? " bajo" : ""}${x + ancho / 2 > .5 ? " derecha" : ""}`;
    e.style.cssText = `left:${x * 100}%;top:${y * 100}%;width:${ancho * 100}%;height:${alto * 100}%`;
    e.append(Object.assign(document.createElement("span"), { textContent: `${nombrar(o)} ${o.seguridad} %` }));
    return e;
  }));
}
(async () => {
  for (;;) {
    if (visible()) try {
      const d = await datos(), todas = Object.values(d.camaras).filter((c) => !c.apagada), mal = todas.filter((c) => !c.bien), sin = todas.filter((c) => c.bien && !c.graba);
      ultimas = d.camaras;
      for (const t of camaras) {
        marcar(t);
        const c = d.camaras[t.dataset.camara];
        if (!c) continue;
        t.classList.toggle("caida", !c.bien);
        t.classList.toggle("alguien", c.bien && c.objetos.some((o) => o.label.startsWith("person")));
        poner(t.querySelector(".ve"), frase(c));
        poner(t.querySelector(".ronda"), c.ronda || "");
      }
      poner($("casa"), casa(todas));
      const cuales = (que, cs) => cs.length ? `${que}: ${cs.map((c) => c.titulo).join(", ")}. ` : "", fallan = mal.length + sin.length;
      poner($("salud"), cuales("Sin imagen", mal) + cuales("No se está grabando", sin) + (!fallan ? "Todas las cámaras están grabando." : fallan < todas.length ? "Las demás están grabando." : ""));
      $("salud").classList.toggle("mal", fallan > 0);
    } catch { ultimas = {}; camaras.forEach(marcar); poner($("casa"), "El sistema no responde"); poner($("salud"), "Se sigue intentando. Si no vuelve en unos minutos, fijate que la PC de las cámaras esté prendida.") }
    await espera(llave.checked ? 1000 : 2000); // con recuadros, al ritmo de las fotos
  }
})();
