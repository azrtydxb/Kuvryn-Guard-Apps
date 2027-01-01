#!/bin/bash
# Runs once as root, when the machine starts for the first time.
# Ubiquiti says what it needs: https://help.ui.com/hc/en-us/articles/34210126298775
# A service tries again until it is done, because the internet can be away at first.
set -eu
[ -e /swapfile ] || { fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >>/etc/fstab; }
cat >/usr/local/sbin/install-unifi-os <<'EOF'
#!/bin/bash
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=300 update
apt-get -o DPkg::Lock::Timeout=300 install -y podman slirp4netns uidmap curl jq nftables
systemctl enable --now unifi-os-https
case $(uname -m) in x86_64) for=linux-x64 ;; *) for=linux-arm64 ;; esac
cd /var/tmp
curl -fsS "https://fw-update.ubnt.com/api/firmware-latest?filter=eq~~product~~unifi-os-server&filter=eq~~platform~~$for" | jq -e '._embedded.firmware[0]' >unifi-os.json
url=$(jq -er ._links.data.href unifi-os.json)
sum=$(jq -er .sha256_checksum unifi-os.json)
[[ $url == https://* ]]
curl -fsS --retry 5 -o unifi-os-server "$url"
echo "$sum  unifi-os-server" | sha256sum -c
chmod +x unifi-os-server
echo y | ./unifi-os-server
systemctl is-enabled uosserver
rm -f unifi-os-server unifi-os.json
systemctl disable install-unifi-os
EOF
chmod 755 /usr/local/sbin/install-unifi-os
cat >/etc/systemd/system/install-unifi-os.service <<'EOF'
[Unit]
Description=Install UniFi OS Server
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=0
[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=/usr/local/sbin/install-unifi-os
Restart=on-failure
RestartSec=60
[Install]
WantedBy=multi-user.target
EOF
# As on a UniFi console, its web page is at the usual port. The server itself only knows 11443.
cat >/etc/unifi-os-https.nft <<'EOF'
table inet unifi-os-https
delete table inet unifi-os-https
table inet unifi-os-https {
  chain arriving {
    type nat hook prerouting priority dstnat; policy accept;
    fib daddr type local tcp dport 443 redirect to :11443
  }
  chain own {
    type nat hook output priority -100; policy accept;
    fib daddr type local tcp dport 443 redirect to :11443
  }
}
EOF
cat >/etc/systemd/system/unifi-os-https.service <<'EOF'
[Unit]
Description=Open UniFi OS Server at port 443
After=nftables.service ufw.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/unifi-os-https.nft
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable install-unifi-os
systemctl start --no-block install-unifi-os
