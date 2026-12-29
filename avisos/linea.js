// Línea de tiempo: al pasar o tocar, cuenta qué hubo en ese cuarto de hora. Sin esto, lo mismo está en palabras en "Hora por hora".
for (const l of document.querySelectorAll(".linea")) {
  const ratos = JSON.parse(l.dataset.ratos), dice = l.querySelector(".dice"), tiras = [...l.querySelectorAll("svg")], raya = document.createElement("i");
  raya.className = "raya";
  const hora = (k) => `${String(Math.floor(k / 4)).padStart(2, "0")}:${String((k % 4) * 15).padStart(2, "0")}`;
  const ver = (e) => {
    const c = tiras[0].getBoundingClientRect(), k = Math.min(Math.max(Math.floor((e.clientX - c.left) / c.width * ratos.length), 0), ratos.length - 1), [minutos, hechos, hay] = ratos[k];
    raya.style.left = `${c.left - l.getBoundingClientRect().left + (k + .5) / ratos.length * c.width}px`;
    l.append(raya);
    const que = [minutos && `${minutos} min de movimiento`, hechos.slice(0, 4).join(", ") + (hechos.length > 4 ? ` y ${hechos.length - 4} más` : "")].filter(Boolean).join(". ") || (hay ? "sin novedades" : "no hay grabación");
    dice.textContent = `${hora(k)} a ${hora(k + 1)}: ${que}. `;
    if (hay) dice.append(Object.assign(document.createElement("a"), { textContent: "Ver la grabación", tabIndex: -1, href: `/grabaciones?${new URLSearchParams({ camara: l.dataset.camara, dia: l.dataset.dia, hora: hora(k) })}` }));
  };
  for (const t of tiras) { t.onpointermove = (e) => { if (e.pointerType === "mouse" || e.pressure) ver(e) }; t.onpointerdown = ver }
}
