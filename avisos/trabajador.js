// Recibe los avisos aunque la página esté cerrada.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("push", (e) => {
  const d = e.data?.json() ?? { titulo: "Aviso de las cámaras", texto: "", ir: "/" };
  e.waitUntil(self.registration.showNotification(d.titulo, { body: d.texto, lang: "es-AR", icon: "/avisos/icono.svg", data: d.ir, requireInteraction: !["silencioso", "normal"].includes(d.nivel), ...d.nivel === "silencioso" ? { silent: true } : { vibrate: [300, 150, 300] } }));
});
self.addEventListener("notificationclick", (e) => { e.notification.close(); e.waitUntil(self.clients.openWindow(e.notification.data)) });
