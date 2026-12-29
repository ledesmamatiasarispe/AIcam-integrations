// Página de una cámara: video en vivo con sonido, lo que ve en texto, los botones para moverla y hablar por su parlante.
import { VideoRTC } from "/video-rtc.js";
import { datos, espera, foto, frase, poner, visible } from "/avisos/comun.js";
const $ = (id) => document.getElementById(id), camara = $("vivo").dataset.camara;
let callado = false; // mientras se graba la voz no cambia ningún texto: el lector de pantalla lo diría, y quedaría en el mensaje

class Vivo extends VideoRTC {
  oninit() {
    super.oninit();
    this.video.className = "video";
    this.video.setAttribute("aria-label", "Video en vivo");
    this.video.addEventListener("playing", () => { this.hidden = false; $("foto").hidden = true });
  }
}
customElements.define("video-vivo", Vivo);
const vivo = document.createElement("video-vivo");
vivo.mode = "mse,mp4,mjpeg";
vivo.hidden = true; // hasta que arranque se ve la foto
$("foto").after(vivo);
vivo.src = `/api/ws?src=${encodeURIComponent(camara)}`;

(async () => {
  while (vivo.hidden) {
    if (visible()) try { await foto($("foto"), camara, 720) } catch { await espera(3000) }
    await espera(500);
  }
})();
(async () => {
  for (;;) {
    if (visible() && !callado) try {
      const c = (await datos()).camaras[camara];
      if (callado) continue; // empezó a grabar mientras llegaban los datos
      poner($("resumen"), frase(c));
      poner($("ronda"), c.ronda || "");
    } catch { if (!callado) poner($("resumen"), "El sistema no responde. Se sigue intentando.") }
    await espera(2000);
  }
})();

if ($("mando")) {
  const botones = [...$("mando").querySelectorAll("button")];
  let sigue = null, desde = 0;
  const mandar = async (x, y) => {
    try {
      const r = await fetch(`/api/mover/${camara}?${new URLSearchParams({ x, y })}`, { method: "POST" });
      if (!r.ok) throw new Error(r.status);
      poner($("falla"), "");
    } catch { poner($("falla"), "La cámara no respondió a la orden.") }
  };
  const frenar = async () => {
    if (!sigue) return;
    clearInterval(sigue);
    sigue = null;
    const falta = 400 - (Date.now() - desde); // un toque corto igual mueve un poco
    if (falta > 0) await espera(falta);
    if (!sigue) mandar(0, 0);
  };
  const mover = (b) => {
    if (sigue) clearInterval(sigue);
    const { x, y } = b.dataset;
    desde = Date.now();
    mandar(x, y);
    sigue = setInterval(() => mandar(x, y), 400); // si se corta la red, la cámara frena sola en un segundo
  };
  for (const b of botones) {
    b.onpointerdown = (e) => { if (e.button === 0) { b.setPointerCapture(e.pointerId); mover(b) } };
    b.onpointerup = b.onpointercancel = frenar;
    b.oncontextmenu = (e) => e.preventDefault();
    b.onclick = (e) => { if (e.detail === 0 && !sigue) { mover(b); frenar() } }; // teclado o lector de pantalla
  }
  const boton = (e) => !e.ctrlKey && !e.altKey && !e.metaKey && !/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && botones.find((b) => b.dataset.tecla === e.key.toLowerCase());
  addEventListener("keydown", (e) => { const b = boton(e); if (b && !e.repeat) mover(b) });
  addEventListener("keyup", (e) => { if (botones.some((b) => b.dataset.tecla === e.key.toLowerCase())) frenar() });
  addEventListener("blur", frenar);
}

if ($("hablar")) {
  const boton = $("hablar"), TOPE = 30;
  let elegir = null, ocupado = false; // elegir: lo que se toca mientras graba
  const decir = (texto, mal = false) => { $("dicho").classList.toggle("mal", mal); poner($("dicho"), texto) };
  const sinCancelar = () => { if (document.activeElement === $("callar")) boton.focus(); $("callar").hidden = true };
  const tono = async (audio) => {
    const o = audio.createOscillator(), volumen = audio.createGain();
    volumen.gain.value = .2;
    o.connect(volumen).connect(audio.destination);
    o.start();
    await espera(200);
    o.stop();
  };
  /** El mensaje grabado, o null si se canceló. */
  const grabar = async (audio, eleccion) => {
    const microfono = await navigator.mediaDevices.getUserMedia({ audio: true }), muda = vivo.video?.muted;
    let reloj;
    try {
      callado = true;
      if (vivo.video) vivo.video.muted = true; // que no se grabe lo que se oye de la cámara
      decir("Grabando después del tono.");
      if (await Promise.race([eleccion, espera(2500)])) return null; // mientras, el lector de pantalla termina de hablar: si no, se graba
      await tono(audio);
      const g = new MediaRecorder(microfono, { audioBitsPerSecond: 32000 }), trozos = [], fin = new Promise((r) => { g.onstop = r }), desde = Date.now();
      g.ondataavailable = (e) => trozos.push(e.data);
      g.start();
      const contar = () => poner($("cuanto"), `Grabando: ${Math.round((Date.now() - desde) / 1000)} de ${TOPE} segundos.`);
      contar();
      reloj = setInterval(contar, 1000);
      const como = await Promise.race([eleccion, fin, espera(TOPE * 1000)]);
      if (g.state !== "inactive") g.stop();
      await fin;
      return como === "cancelar" ? null : new Blob(trozos);
    } finally {
      clearInterval(reloj);
      callado = false;
      poner($("cuanto"), "");
      for (const p of microfono.getTracks()) p.stop();
      if (vivo.video) vivo.video.muted = muda;
    }
  };
  const mensaje = async () => {
    const audio = new AudioContext(); // acá, con el toque: después el iPhone no lo deja sonar
    try {
      boton.textContent = "Terminar y mandar";
      $("callar").hidden = false;
      const voz = await grabar(audio, new Promise((r) => { elegir = r }));
      elegir = null;
      sinCancelar();
      if (!voz) return decir("Cancelado. No se mandó nada.");
      boton.textContent = "Enviando";
      boton.setAttribute("aria-disabled", "true"); // disabled le sacaría el foco al lector de pantalla
      decir("Enviando. Tarda un poco más que lo que hablaste.");
      const r = await fetch(`/api/hablar/${camara}`, { method: "POST", body: voz });
      if (r.status === 401) return location.reload(); // se venció la sesión
      if (r.ok) decir("Listo. El mensaje llegó entero a la cámara.");
      else decir((await r.json().catch(() => ({}))).message || "No se pudo mandar el mensaje. Probá de nuevo.", true);
    } finally { audio.close() }
  };
  const FALLAS = { NotAllowedError: "El navegador no tiene permiso para usar el micrófono. Habilitalo en los permisos de esta página y probá de nuevo.", NotFoundError: "No se encontró un micrófono en este aparato.", NotReadableError: "No se pudo usar el micrófono. Puede que lo esté usando otra aplicación." };
  $("callar").onclick = () => elegir?.("cancelar");
  boton.onclick = async () => {
    if (elegir) return elegir("mandar");
    if (ocupado) return;
    ocupado = true;
    decir("Preparando el micrófono."); // también borra lo anterior: un texto repetido no se vuelve a leer
    try {
      if (navigator.mediaDevices && window.MediaRecorder) await mensaje();
      else decir("Este navegador no puede grabar la voz. Probá con otro, o actualizalo.", true);
    } catch (x) { decir(FALLAS[x.name] || "Se cortó la conexión. No se sabe si el mensaje salió.", true) }
    elegir = null;
    ocupado = false;
    sinCancelar();
    boton.textContent = "Empezar a hablar";
    boton.removeAttribute("aria-disabled");
  };
}
