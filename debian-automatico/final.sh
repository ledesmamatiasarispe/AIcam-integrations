#!/bin/sh
# corre al final del instalador; /target es el sistema nuevo
mkdir -p /target/root/extra && cp /extra/* /target/root/extra/
cat > /target/root/extra/dentro.sh <<'FIN'
set -x
install -d -m700 -o matias -g matias /home/matias/.ssh
install -m600 -o matias -g matias /root/extra/llave.pub /home/matias/.ssh/authorized_keys
echo 'matias ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/matias; chmod 440 /etc/sudoers.d/matias
printf 'PasswordAuthentication no\nPermitRootLogin no\n' > /etc/ssh/sshd_config.d/10-llave.conf
cp /root/extra/ts.gpg /usr/share/keyrings/tailscale-archive-keyring.gpg
cp /root/extra/ts.list /etc/apt/sources.list.d/tailscale.list
chmod 644 /usr/share/keyrings/tailscale-archive-keyring.gpg /etc/apt/sources.list.d/tailscale.list
dpkg -i /root/extra/tailscale.deb
install -d -m700 /var/lib/tailscale
[ -f /root/extra/tailscaled.state ] && install -m600 /root/extra/tailscaled.state /var/lib/tailscale/tailscaled.state
systemctl enable tailscaled ssh
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
echo 'GRUB_DISABLE_OS_PROBER=false' > /etc/default/grub.d/windows.cfg
update-grub
FIN
in-target sh -c 'mkdir -p /etc/default/grub.d; sh /root/extra/dentro.sh > /var/log/final.log 2>&1'
rm -rf /target/root/extra
exit 0
