#!/bin/bash
# arma ./esp con el instalador; uso: armar.sh (dentro del contenedor)
set -e; cd /w; rm -rf arbol esp; mkdir -p arbol/usr/lib/firmware/rtl_nic arbol/extra esp
cp fw/usr/lib/firmware/rtl_nic/rtl8168* arbol/usr/lib/firmware/rtl_nic/
cp extra/* arbol/extra/; [ -s ts-state/tailscaled.state ] && [ "$1" = final ] && cp ts-state/tailscaled.state arbol/extra/
cp preseed.cfg arbol/
(cd arbol && find preseed.cfg extra usr/lib/firmware/rtl_nic | cpio -o -H newc --owner=0:0 --quiet | gzip -1) > mas.gz
cat initrd.gz mas.gz > esp/initrd.gz; cp linux esp/linux
grub-mkstandalone -O x86_64-efi -o esp/grubx64.efi --modules="part_gpt fat search search_fs_file linux normal configfile" "boot/grub/grub.cfg=grub.cfg" 
ls -la esp
