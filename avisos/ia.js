// Página "Lo que ve la IA": refresca la imagen con recuadros y describe en texto lo detectado.
const $ = (id) => document.getElementById(id);
const NOMBRES = { person: ["persona", "personas"], car: ["auto", "autos"] };
const espera = (ms) => new Promise((r) => setTimeout(r, ms));
const visible = () => document.visibilityState === "visible";

async function imagen() {
  for (;;) {
    if (visible()) {
      const q = new URLSearchParams({ bbox: 1, timestamp: 0, motion: $("movimiento").checked ? 1 : 0, regions: $("zonas").checked ? 1 : 0, t: Date.now() });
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

$("voz").addEventListener("change", () => $("resumen").setAttribute("aria-live", $("voz").checked ? "polite" : "off"));
imagen();
texto();
