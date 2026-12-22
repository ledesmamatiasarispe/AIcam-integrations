#!/bin/bash
set -e; cd /v
if [ "$1" = nuevo ]; then
  rm -f d.img; truncate -s 30G d.img
  sfdisk -q d.img <<P
label: gpt
size=200M, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B
size=16M, type=E3C9E316-0B5C-4DB8-817D-F92DF00215AE
size=8G, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7
start=60000000, size=761M, type=DE94BBA4-06D1-4D40-A16A-BFD50179D6AC
P
  sfdisk -l d.img
  truncate -s 200M e.img; mkfs.vfat -F32 e.img >/dev/null
  mmd -i e.img ::EFI ::EFI/Microsoft ::EFI/Microsoft/Boot ::EFI/instalador ::EFI/BOOT
  mcopy -i e.img /w/esp/linux /w/esp/initrd.gz /w/esp/grubx64.efi ::EFI/instalador/
  mcopy -i e.img /w/esp/grubx64.efi ::EFI/BOOT/BOOTX64.EFI
  mcopy -i e.img /w/esp/grubx64.efi ::EFI/Microsoft/Boot/bootmgfw.efi
  dd if=e.img of=d.img bs=1M seek=1 conv=notrunc status=none
  truncate -s 8G n.img; mkntfs -q -F -L Windows n.img; echo intacto > marca; ntfscp -f n.img marca marca.txt
  sha256sum n.img > ntfs.sha
  dd if=n.img of=d.img bs=1M seek=217 conv=notrunc,sparse status=none; rm n.img e.img
  cp /usr/share/OVMF/OVMF_VARS_4M.fd vars.fd
fi
exec qemu-system-x86_64 -enable-kvm -cpu host -m 2500 -smp 4 -machine q35 -no-reboot \
 -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=vars.fd \
 -drive file=d.img,if=none,id=n,format=raw,discard=unmap,cache=unsafe -device nvme,drive=n,serial=x \
 -nic user,model=e1000e,hostfwd=tcp:127.0.0.1:2299-:22 -display none -vga std -monitor unix:/v/mon,server,nowait
