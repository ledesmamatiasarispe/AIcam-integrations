# Reglas del proyecto

- **Estilo:** toda página nueva tiene que verse igual que Frigate. Armarla con `marco()` de `avisos/avisos.py`, que carga la hoja de estilos de Frigate y encima `avisos/estilo.css`. Reutilizar sus clases (`tarjeta`, `fila`, `llave`, `boton`, `ayuda`, `mensaje`) y las variables de color de Frigate; nada de colores fijos ni estilos sueltos.
- **Accesibilidad:** el usuario es ciego y usa lector de pantalla. Cada control con su etiqueta, títulos en orden, avisos con `role="status"`, nada que dependa solo del color. Probar en claro y oscuro, celular y PC.
- **Integración:** todo entra por la misma dirección y con el ingreso de Frigate. Textos en castellano rioplatense.
- **Público:** el repositorio es público. Nunca subir `.env`, claves, direcciones IP, nombre del canal de ntfy ni imágenes de las cámaras.
- Probar con `python3 avisos/avisos.py probar`. Instalar o actualizar con `instalar.sh`.
