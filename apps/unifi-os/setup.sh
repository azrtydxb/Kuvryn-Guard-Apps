#!/bin/bash
# Runs once as root, when the machine starts for the first time.
# Ubiquiti says what it needs: https://help.ui.com/hc/en-us/articles/34210126298775
# A service tries again, because the internet can be away at first. It waits longer each time, and
# gives up after ten times until the machine starts again.
set -eu
[ -e /swapfile ] || { fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >>/etc/fstab; }
cat >/usr/local/sbin/install-unifi-os <<'EOF'
#!/bin/bash
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
keep=/var/lib/install-unifi-os
# When Ubiquiti's installer runs again, it only says that this version is installed, and fails. So after a
# try that was cut short, by a restart for example, the page of the server decides whether all is done.
done_when_it_answers() {
  set +x
  for _ in {1..60}; do
    if systemctl is-enabled -q uosserver && curl -fsk -m 5 -o /dev/null https://127.0.0.1:11443/; then
      echo "UniFi OS Server answers."
      rm -rf "$keep"
      systemctl disable install-unifi-os
      exit 0
    fi
    sleep 10
  done
  set -x
}
force=
if systemctl is-enabled -q uosserver; then
  done_when_it_answers
  force=--force-install
fi
apt-get -o DPkg::Lock::Timeout=300 update
apt-get -o DPkg::Lock::Timeout=300 install -y podman slirp4netns uidmap curl jq nftables
systemctl enable --now unifi-os-https
case $(uname -m) in x86_64) for=linux-x64 ;; *) for=linux-arm64 ;; esac
mkdir -p "$keep"
cd "$keep"
curl -fsS "https://fw-update.ubnt.com/api/firmware-latest?filter=eq~~product~~unifi-os-server&filter=eq~~platform~~$for" | jq -e '._embedded.firmware[0]' >newest.json
url=$(jq -er ._links.data.href newest.json)
sum=$(jq -er .sha256_checksum newest.json)
[[ $url == https://* ]]
# It is large, so one that arrived whole is used again after a failure.
if ! echo "$sum  installer" | sha256sum -c; then
  curl -fsS --retry 5 -o installer "$url"
  echo "$sum  installer" | sha256sum -c
fi
chmod +x installer
echo y | ./installer $force || echo "The installer failed. Maybe the server starts anyway."
done_when_it_answers
exit 1
EOF
chmod 755 /usr/local/sbin/install-unifi-os
cat >/etc/systemd/system/install-unifi-os.service <<'EOF'
[Unit]
Description=Install UniFi OS Server
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=2d
StartLimitBurst=10
[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=/usr/local/sbin/install-unifi-os
Restart=on-failure
RestartSec=60
RestartSteps=6
RestartMaxDelaySec=1h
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
