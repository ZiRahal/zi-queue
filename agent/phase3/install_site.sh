#!/bin/bash
# One-time install on the VM, run as root: sudo bash install_site.sh
# Pulls the two files from the private repo, checks pinned sha256, installs, restarts.
set -e
AH=/var/lib/rahalagent/rahal-agent
B=https://api.github.com/repos/ZiRahal/zi-queue/contents/agent/phase3
H_CTL=1fa6eca57d7fb2637c83e438a081215007b56376b88214ee7f5bd1af870ab8cf
H_AGENT=b445ebc469f7d3fe2a4c7ee31663f3b2b087268bf8e26dece99210f41ecbd977
T=$(cat $AH/token)
AGPATH=$(systemctl cat rahal-agent | sed -n 's/^ExecStart=.* \(\/[^ ]*\.py\).*/\1/p' | head -1)
[ -f "$AGPATH" ] || { echo "agent file not found, nothing changed"; exit 1; }
echo "agent file: $AGPATH"
mkdir -p /etc/rahal-agent
get(){ curl -fsS -H "Authorization: Bearer $T" -H "Accept: application/vnd.github.raw" "$B/$1" -o "/tmp/$1"; }
get rahal_site_ctl.py; get rahal_agent_0.4.py
echo "$H_CTL  /tmp/rahal_site_ctl.py" | sha256sum -c -
echo "$H_AGENT  /tmp/rahal_agent_0.4.py" | sha256sum -c -
python3 -m py_compile /tmp/rahal_site_ctl.py /tmp/rahal_agent_0.4.py
install -m 755 -o root -g root /tmp/rahal_site_ctl.py /usr/local/sbin/rahal-site-ctl
for d in in tmp out; do install -d -m 755 -o rahalagent -g rahalagent $AH/req/site/$d; done
install -d -m 700 /var/lib/rahal-site /var/backups/rahal-site
sed -E 's/ namespaces="[^"]*"//' $AH/allowed_signers > /tmp/ss
grep -q ssh- /tmp/ss
install -m 644 -o root -g root /tmp/ss /etc/rahal-agent/site_signers
cat > /etc/systemd/system/rahal-site-ctl.service <<'U'
[Unit]
Description=Rahal website script helper (signed, hash-pinned)
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /usr/local/sbin/rahal-site-ctl
TimeoutStartSec=420
U
cat > /etc/systemd/system/rahal-site-ctl.path <<'U'
[Unit]
Description=Watch for signed website script requests
[Path]
DirectoryNotEmpty=/var/lib/rahalagent/rahal-agent/req/site/in
Unit=rahal-site-ctl.service
[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload
systemctl enable --now rahal-site-ctl.path
cp -a "$AGPATH" /root/rahal_agent_prev.py
install -m 755 /tmp/rahal_agent_0.4.py "$AGPATH"
systemctl restart rahal-agent
sleep 3; systemctl is-active rahal-agent rahal-site-ctl.path
echo INSTALLED
