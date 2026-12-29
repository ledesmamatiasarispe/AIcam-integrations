// Avisa en texto si el video no se puede ver, y el botón para verlo con sonido.
const boton = document.getElementById("reproducir"), video = document.getElementById("video"), aviso = document.getElementById("aviso");
aviso.textContent = "Preparando el video.";
video.addEventListener("canplay", () => { aviso.textContent = "" });
video.addEventListener("error", async () => {
  const r = await fetch(video.src, { headers: { Range: "bytes=0-0" } }).catch(() => null);
  aviso.textContent = r?.status === 404 ? "No hay nada grabado en ese momento. Si recién pasó, probá en medio minuto." : "No se pudo abrir el video. Probá de nuevo en un rato.";
});
boton.onclick = () => { if (video.paused) { video.muted = false; video.play().catch(() => {}) } else video.pause() }; // si falla, lo cuenta el aviso
for (const e of ["play", "pause", "ended"]) video.addEventListener(e, () => { boton.textContent = video.paused ? "Reproducir con sonido" : "Pausar" });
if (video.error) video.dispatchEvent(new Event("error"));
