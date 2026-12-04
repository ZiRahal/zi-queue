#!/bin/bash
# Read-only probe: prints versions and hashes of the website files. Changes nothing.
date -u; hostname
for f in /opt/zibot/current/zi/web.py; do [ -f "$f" ] && sha256sum "$f" || echo "missing $f"; done
[ -d /opt/zibot-ui ] && find /opt/zibot-ui -maxdepth 2 -type f | head -30 | xargs -r sha256sum || echo "missing /opt/zibot-ui"
systemctl is-active rahal-agent
