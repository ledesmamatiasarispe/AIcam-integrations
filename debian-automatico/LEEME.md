# Debian automático

Instala Debian 13 en el espacio libre del disco, sin tocar Windows y sin preguntar nada.
Se probó en una máquina virtual y en una PC real con arranque UEFI y Secure Boot apagado.

**Cuidado:** no agregar `partman-auto/method` ni `partman-auto/disk` a `preseed.cfg`. Anulan la opción de usar solo el espacio libre y borran Windows. Ensayar siempre antes con `vm.sh nuevo`.

En esta carpeta faltan a propósito las piezas que se bajan o son secretas (git las ignora):

- `linux` e `initrd.gz`: del instalador netboot de Debian, comprobando su SHA256.
- `fw/`: el paquete `firmware-realtek` descomprimido.
- `extra/`: `final.sh`, `llave.pub` (llave SSH), `tailscale.deb`, `ts.gpg` y `ts.list`.
- `ts-state/tailscaled.state`: identidad de Tailscale ya autorizada, **una distinta por equipo**.
- En `preseed.cfg`, la línea `d-i passwd/user-password-crypted password` con la clave cifrada.

`armar.sh final` deja en `esp/` lo que va a la partición EFI, en `\EFI\instalador`. Al terminar hay que borrarlo de ahí, porque contiene la identidad de Tailscale.
