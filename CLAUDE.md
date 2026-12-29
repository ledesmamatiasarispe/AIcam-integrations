# Reglas del proyecto

- **Estilo:** todas las páginas tienen que verse igual. Armarlas con `marco()` de `avisos/marco.py` y `avisos/estilo.css`. Reutilizar sus clases (`tarjeta`, `fila`, `llave`, `boton`, `ayuda`, `mensaje`) y sus variables de color; nada de colores fijos ni estilos sueltos. Títulos en minúscula, salvo la primera letra. Para rediseñar, usar las skills `frontend-design` y `web-design-guidelines`.
- **Accesibilidad:** el usuario es ciego y usa lector de pantalla. Cada control con su etiqueta, títulos en orden, avisos con `role="status"`, nada que dependa solo del color. Probar en claro y oscuro, celular y PC.
- **Integración:** todo entra por la misma dirección. La página está abierta a internet: cualquier ruta nueva tiene que pedir ingreso (`avisos/ingreso.py`). Textos en castellano rioplatense.
- **Sin Frigate:** el motor es propio (`avisos/motor.py`); su API interna conserva algunas rutas con la forma de Frigate porque la usan la ronda y los avisos.
- **Público:** el repositorio es público. Nunca subir `.env`, claves, direcciones IP, nombre del canal de ntfy ni imágenes de las cámaras.
- Probar con las pruebas del README. Instalar o actualizar con `instalar.sh`.
