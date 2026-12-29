// Página "Lo que ve la IA": refresca la imagen con recuadros y describe en texto lo detectado.
const $ = (id) => document.getElementById(id);
const NOMBRES = { person: ["persona", "personas"], car: ["auto", "autos"], dog: ["perro", "perros"], cat: ["gato", "gatos"], bicycle: ["bicicleta", "bicicletas"], motorcycle: ["moto", "motos"], bus: ["colectivo", "colectivos"], truck: ["camión", "camiones"], bird: ["pájaro", "pájaros"], backpack: ["mochila", "mochilas"], handbag: ["cartera", "carteras"], suitcase: ["valija", "valijas"] };
const espera = (ms) => new Promise((r) => setTimeout(r, ms));
const visible = () => document.visibilityState === "visible";

async function imagen() {
  for (;;) {
    if (visible()) {
      const q = new URLSearchParams({ bbox: 0, timestamp: 0, motion: $("movimiento").checked ? 1 : 0, regions: $("zonas").checked ? 1 : 0, t: Date.now() });
      const nueva = new Image();
      nueva.src = `/api/${encodeURIComponent($("camara").value)}/latest.jpg?${q}`;
      try {
        await nueva.decode();
        $("video").src = nueva.src;
        $("falla").textContent = "";
      } catch {
        $("falla").textContent = "No llega la imagen. Se sigue intentando.";
        await espera(3000);
      }
    }
    await espera(200);
  }
}

async function texto() {
  for (;;) {
    if (visible()) {
      try {
        const r = await fetch(`/api/events?${new URLSearchParams({ in_progress: 1, limit: 50, cameras: $("camara").value })}`);
        if (!r.ok) throw r.status;
        const eventos = await r.json(), cuenta = {};
        for (const e of eventos) cuenta[e.label] = (cuenta[e.label] || 0) + 1;
        const partes = Object.entries(cuenta).map(([l, n]) => `${n} ${(NOMBRES[l] || [l, l])[n > 1 ? 1 : 0]}`);
        const resumen = partes.length ? `Ahora detecta ${partes.join(" y ")}.` : "Ahora no detecta a nadie.";
        // solo se toca si cambió: así el lector de pantalla no repite lo mismo
        if ($("resumen").textContent !== resumen) $("resumen").textContent = resumen;
        $("detalle").replaceChildren(...eventos.map((e) => {
          const li = document.createElement("li");
          const hora = new Date(e.start_time * 1000).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", hour12: false });
          const seguridad = Math.floor((e.data?.top_score || 0) * 100);
          const nombre = [e.sub_label].flat()[0];
          li.textContent = `${nombre ? `Parece ${nombre.replaceAll("_", " ")}, ` : ""}${(NOMBRES[e.label] || [e.label])[0]}, desde las ${hora}, hasta ${seguridad} % de seguridad`;
          return li;
        }));
      } catch {
        $("resumen").textContent = "No se puede leer lo que detecta. Si sigue así, volvé a ingresar.";
      }
    }
    await espera(2000);
  }
}

// todo lo que se reconoce, muebles incluidos; se pregunta solo mientras la página está a la vista
async function objetos() {
  for (;;) {
    const prendido = $("cosas").checked, camara = $("camara").value;
    $("todo").hidden = !prendido;
    if (!prendido) $("marcas").replaceChildren();
    if (prendido && visible()) {
      try {
        const r = await fetch(`/avisos/ia/objetos?${new URLSearchParams({ camara })}`);
        if (!r.ok) throw r.status;
        const cosas = await r.json();
        if (camara !== $("camara").value || !$("cosas").checked) continue;
        const cuenta = new Map();
        for (const c of cosas) cuenta.set(c.nombre, [...(cuenta.get(c.nombre) || []), c.seguridad]);
        const textos = [...cuenta].map(([n, s]) => `${n}${s.length > 1 ? `, ${s.length} veces` : ""}, hasta ${Math.max(...s)} % de seguridad`);
        const total = cosas.length ? `Reconoce ${cosas.length} ${cosas.length > 1 ? "cosas" : "cosa"} en este momento.` : "No reconoce nada en este momento.";
        if ($("cuantos").textContent !== total) $("cuantos").textContent = total;
        // solo se toca si cambió: así el lector de pantalla no pierde el lugar
        if ([...$("objetos").children].map((li) => li.textContent).join("|") !== textos.join("|"))
          $("objetos").replaceChildren(...textos.map((t) => Object.assign(document.createElement("li"), { textContent: t })));
        $("marcas").replaceChildren(...cosas.map((c) => {
          const d = document.createElement("div");
          d.className = "marca";
          [d.style.left, d.style.top, d.style.width, d.style.height] = c.caja.map((v) => `${v * 100}%`);
          d.append(Object.assign(document.createElement("span"), { textContent: `${c.nombre} ${c.seguridad} %` }));
          return d;
        }));
      } catch {
        $("cuantos").textContent = "No se puede leer lo que reconoce. Se sigue intentando.";
        $("objetos").replaceChildren();
        $("marcas").replaceChildren();
        await espera(3000);
      }
    }
    await espera(prendido ? 2000 : 300);
  }
}

$("camara").addEventListener("change", () => { $("marcas").replaceChildren(); $("objetos").replaceChildren(); $("cuantos").textContent = "Cargando."; });
$("voz").addEventListener("change", () => $("resumen").setAttribute("aria-live", $("voz").checked ? "polite" : "off"));
imagen();
texto();
objetos();
