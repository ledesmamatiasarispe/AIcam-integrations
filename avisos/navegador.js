// Prende los avisos en este aparato.
const boton = document.getElementById("prender"), estado = document.getElementById("aparato"), decir = (t) => { estado.textContent = t };
const anda = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
if (!anda) decir(/iPhone|iPad/.test(navigator.userAgent) ? "En iPhone, primero agregá esta página a la pantalla de inicio desde el botón Compartir, y abrila desde ahí." : /AIcamApp/.test(navigator.userAgent) ? "La aplicación no recibe avisos por su cuenta. Los de siempre te siguen llegando igual." : "Este navegador no permite avisos.");
else {
  if (Notification.permission === "denied") decir("Los avisos de esta página están bloqueados en este navegador. Se cambian en los permisos del sitio.");
  else boton.hidden = false;
  navigator.serviceWorker.getRegistration("/").then((r) => r?.pushManager.getSubscription()).then((s) => { if (s) { decir("Este aparato ya recibe avisos."); boton.textContent = "Volver a anotar este aparato" } });
  boton.onclick = async () => {
    boton.disabled = true;
    try {
      if (await Notification.requestPermission() !== "granted") return decir("No se prendieron: falta darle permiso al navegador.");
      decir("Un momento.");
      await navigator.serviceWorker.register("/trabajador.js", { scope: "/" });
      const r = await navigator.serviceWorker.ready, vieja = await r.pushManager.getSubscription();
      await vieja?.unsubscribe();
      const s = await r.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: boton.dataset.clave });
      const p = await fetch("/avisos/navegador", { method: "POST", body: new URLSearchParams({ accion: "anotar", sub: JSON.stringify(s) }) });
      if (!p.ok) throw new Error((await p.json().catch(() => ({}))).error || `Error ${p.status}.`);
      location.href = "/avisos/navegador?hecho=anotar";
    } catch (e) { decir(`No se pudo. ${e.message}`) } finally { boton.disabled = false }
  };
}
