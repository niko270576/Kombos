#!/bin/sh
# Εγκαθιστά τον Κόμβο Server σαν υπηρεσία που ξεκινάει μόνη της.
#   sudo ./install-linux.sh                    εγκατάσταση ή αναβάθμιση
#   sudo ./install-linux.sh https://ai.site.gr όταν έχεις HTTPS μπροστά (Caddy, nginx)
#   sudo ./install-linux.sh --remove           αφαίρεση, τα δεδομένα μένουν
set -eu
APP=/opt/kombos-server DATA=/var/lib/kombos-server UNIT=/etc/systemd/system/kombos-server.service
[ "$(id -u)" = 0 ] || { echo "Τρέξε το με sudo."; exit 1; }
if [ "${1:-}" = "--remove" ]; then
    systemctl disable --now kombos-server 2>/dev/null || true
    rm -rf "$APP" "$UNIT"; systemctl daemon-reload
    echo "Αφαιρέθηκε. Οι χρήστες και τα στατιστικά έμειναν στο $DATA"; exit 0
fi
command -v python3 >/dev/null || { echo "Λείπει η Python 3. Π.χ.: apt install python3"; exit 1; }
command -v ollama >/dev/null || echo "Προσοχή: λείπει το Ollama. Οδηγίες: https://ollama.com/download/linux"
python3 -c "import numpy" 2>/dev/null || echo "Για νευρωνικά δίκτυα στη Νους βάλε και: apt install python3-numpy"
python3 -c "import torch" 2>/dev/null || echo "Για τη Νους 2 (μεγάλα μοντέλα) θέλει PyTorch. Τρέξε από τον Κόμβο το παράδειγμα «νους2 εγκατάσταση»."
id kombos >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin kombos
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$APP/web" "$DATA"
cp "$HERE"/kombos_server.py "$HERE"/core.py "$HERE"/nous.py "$HERE"/nous2.py "$APP/"; cp "$HERE"/web/admin.html "$APP/web/"
chown -R root:root "$APP"; chmod -R a+rX "$APP"; chown -R kombos:kombos "$DATA"; chmod 700 "$DATA"
URL="${1:-}"
[ -n "$URL" ] || URL=$(sed -n 's/.*KOMBOS_URL=\([^ ]*\).*/\1/p' "$UNIT" 2>/dev/null || true)  # κρατάει την παλιά ρύθμιση
HOST=0.0.0.0
case "$URL" in https://*) HOST=127.0.0.1 ;; esac
cat > "$UNIT" <<UNIT_END
[Unit]
Description=Kombos Server
After=network-online.target ollama.service
Wants=network-online.target

[Service]
User=kombos
Environment=KOMBOS_DATA=$DATA HOME=$DATA KOMBOS_HOST=$HOST KOMBOS_URL=$URL OLLAMA_URL=http://127.0.0.1:11434 PYTHONUNBUFFERED=1
ExecStart=$(command -v python3) $APP/kombos_server.py
Restart=always
RestartSec=3
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$DATA
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=multi-user.target
UNIT_END
FIRST=no; [ -f "$DATA/server.json" ] || FIRST=yes
if [ "$FIRST" = yes ]; then
    # ο αριθμός βγαίνει εδώ, ώστε να μη μείνει γραμμένος στο ημερολόγιο του συστήματος
    env KOMBOS_DATA="$DATA" KOMBOS_HOST="$HOST" KOMBOS_URL="$URL" python3 -B "$APP/kombos_server.py" number
    chown -R kombos:kombos "$DATA"
fi
systemctl daemon-reload; systemctl enable kombos-server >/dev/null 2>&1; systemctl restart kombos-server
echo; echo "Έτοιμο. Κατάσταση: systemctl status kombos-server"
[ "$FIRST" = yes ] || echo "Ο αριθμός του server:  sudo -u kombos env KOMBOS_DATA=$DATA KOMBOS_URL=$URL python3 $APP/kombos_server.py number"
