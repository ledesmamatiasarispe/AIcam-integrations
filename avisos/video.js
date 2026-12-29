// Avisa en texto si el video no se puede ver.
const video = document.getElementById("video"), aviso = document.getElementById("aviso");
aviso.textContent = "Preparando el video.";
video.addEventListener("canplay", () => { aviso.textContent = "" });
video.addEventListener("error", async () => {
  const r = await fetch(video.src, { headers: { Range: "bytes=0-0" } }).catch(() => null);
  aviso.textContent = r?.status === 404 ? "No hay nada grabado en ese momento. Si recién pasó, probá en medio minuto." : "No se pudo abrir el video. Probá de nuevo en un rato.";
});
if (video.error) video.dispatchEvent(new Event("error"));
