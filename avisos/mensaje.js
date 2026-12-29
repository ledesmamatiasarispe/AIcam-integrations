// Después de guardar algo, la página vuelve con el resultado ya escrito, y un texto que ya estaba no se anuncia: se lleva el foco ahí para que se lea.
const mensaje = document.querySelector(".mensaje:not(:empty)");
if (mensaje && new URLSearchParams(location.search).has("hecho")) {
  mensaje.tabIndex = -1;
  mensaje.focus();
}
