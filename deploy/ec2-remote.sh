# Runs ON the EC2 (piped by deploy/ec2-deploy.sh with MODE, REV, HOSTNAME_PUBLIC prepended).
set -euo pipefail
BASE="$HOME/humanxai"
PORTS="9350 9351"
UP=/etc/nginx/conf.d/humanxai-upstream.conf
SITE=/etc/nginx/sites-available/humanxai
ACME=/var/www/humanxai-acme
UNIT=/etc/systemd/system/humanxai@.service
DANA="$BASE/dana-venv"
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
H="$HOSTNAME_PUBLIC"
mkdir -p "$BASE/releases" "$BASE/venvs" "$BASE/data"

live_port() { grep -oE '127\.0\.0\.1:[0-9]+' "$UP" 2>/dev/null | cut -d: -f2 || true; }
other_port() { for p in $PORTS; do [ "$p" != "$1" ] && echo "$p" && return; done; }
LIVE="$(live_port)"

health() {  # $1 port: API answers as this app, UI served
  for _ in $(seq 1 60); do
    if curl -sf -m 3 "http://127.0.0.1:$1/api/health" | grep -q '"ok"' \
      && curl -sf -m 20 "http://127.0.0.1:$1/api/twin/job" | grep -q '"workflow"' \
      && curl -sf -m 5 "http://127.0.0.1:$1/" | grep -q 'HumanXai'; then return 0; fi
    sleep 1
  done
  return 1
}

switch_to() {  # $1 port: rewrite the upstream, test nginx, graceful reload (old slot keeps running)
  [ -f "$UP" ] && sudo cp "$UP" "$UP.bak"
  echo "upstream humanxai_live { server 127.0.0.1:$1; keepalive 8; }" | sudo tee "$UP" >/dev/null
  if sudo nginx -t 2>/dev/null; then
    sudo systemctl reload nginx
  else
    if [ -f "$UP.bak" ]; then sudo cp "$UP.bak" "$UP"; else sudo rm -f "$UP"; fi
    echo "nginx -t failed: upstream restored, live unchanged"; exit 1
  fi
}

proxy_block() {
  echo "  location / { proxy_pass http://humanxai_live; proxy_http_version 1.1; proxy_set_header Connection \"\"; proxy_read_timeout 120s; proxy_set_header Host \$host; proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for; proxy_set_header X-Forwarded-Proto \$scheme; }"
}

ensure_site() {  # first deploy: HTTP site with ACME webroot, then a certificate, then HTTPS + redirect
  local cert="/etc/letsencrypt/live/$H/fullchain.pem"
  if [ ! -f "$SITE" ]; then
    sudo mkdir -p "$ACME"
    { echo "server {"; echo "  listen 80; listen [::]:80;"; echo "  server_name $H;"
      echo "  location /.well-known/acme-challenge/ { root $ACME; }"; proxy_block; echo "}"; } | sudo tee "$SITE" >/dev/null
    sudo ln -sfn "$SITE" /etc/nginx/sites-enabled/humanxai
    if sudo nginx -t 2>/dev/null; then sudo systemctl reload nginx; else sudo rm -f /etc/nginx/sites-enabled/humanxai "$SITE"; echo "nginx -t failed on new site: removed"; exit 1; fi
  fi
  if ! sudo test -f "$cert"; then
    sudo certbot certonly --webroot -w "$ACME" -d "$H" --non-interactive --agree-tos --keep-until-expiring --register-unsafely-without-email -q \
      || { echo "certbot failed: site stays on HTTP"; return 0; }
  fi
  if ! sudo grep -q "listen 443" "$SITE"; then
    sudo cp "$SITE" "$SITE.http.bak"
    { echo "server {"; echo "  listen 80; listen [::]:80;"; echo "  server_name $H;"
      echo "  location /.well-known/acme-challenge/ { root $ACME; }"; echo "  location / { return 301 https://\$host\$request_uri; }"; echo "}"
      echo "server {"; echo "  listen 443 ssl; listen [::]:443 ssl;"; echo "  server_name $H;"
      echo "  ssl_certificate /etc/letsencrypt/live/$H/fullchain.pem;"; echo "  ssl_certificate_key /etc/letsencrypt/live/$H/privkey.pem;"
      proxy_block; echo "}"; } | sudo tee "$SITE" >/dev/null
    if sudo nginx -t 2>/dev/null; then sudo systemctl reload nginx; else sudo cp "$SITE.http.bak" "$SITE"; sudo systemctl reload nginx; echo "HTTPS config failed: back to HTTP"; fi
  fi
}

case "$MODE" in
  status)
    echo "live slot: ${LIVE:-none}"
    for p in $PORTS; do echo "slot $p: $(systemctl is-active humanxai@$p 2>/dev/null || true) -> $(readlink "$BASE/slot-$p" 2>/dev/null || echo -)"; done
    exit 0 ;;
  rollback)
    [ -n "$LIVE" ] || { echo "nothing deployed"; exit 1; }
    O="$(other_port "$LIVE")"
    health "$O" || { echo "slot $O is not healthy: rollback refused, live unchanged"; exit 1; }
    switch_to "$O"; echo "rolled back: live $LIVE -> $O ($(readlink "$BASE/slot-$O"))"; exit 0 ;;
esac

# ---- deploy
IDLE="$(other_port "${LIVE:-none}")"; [ -n "$LIVE" ] || IDLE=9350
REL="$BASE/releases/$(date +%Y%m%d%H%M%S)-$REV"
echo "== release $REL -> idle slot $IDLE (live: ${LIVE:-none})"
[ -d "$BASE/repo.git" ] || git init -q --bare "$BASE/repo.git"
git --git-dir="$BASE/repo.git" fetch -q /tmp/humanxai.bundle "+main:main"
mkdir -p "$REL/frontend"
git --git-dir="$BASE/repo.git" archive main | tar -x -C "$REL"
tar -xzf /tmp/humanxai-dist.tgz -C "$REL/frontend"
# back up the shared data before a new release can touch it, then link it into the release
[ -n "$(ls -A "$BASE/data" 2>/dev/null)" ] && tar -czf "$BASE/data-backup-$(date +%Y%m%d%H%M%S).tgz" -C "$BASE" data
rm -rf "$REL/backend/data"; ln -sfn "$BASE/data" "$REL/backend/data"

# App venv: one per requirements hash, built once at low priority, shared by releases
KEY="$(sha256sum "$REL/backend/requirements.txt" | cut -c1-12)"
VENV="$BASE/venvs/$KEY"
if [ ! -f "$VENV/.ok" ]; then
  echo "== app venv $KEY (first time for these dependencies)"
  rm -rf "$VENV"; "$UV" venv -q -p 3.12 "$VENV"
  VIRTUAL_ENV="$VENV" nice -n 10 "$UV" pip install -q -r "$REL/backend/requirements.txt"
  touch "$VENV/.ok"
fi
ln -sfn "$VENV" "$REL/venv"

# Dana runtime (optional, own venv). Without it the same rules run in the Python mirror (shown in the header).
if [ ! -f "$DANA/.ok" ]; then
  echo "== Dana runtime (first time, low priority, up to 15 min)"
  rm -rf "$DANA"; "$UV" venv -q -p 3.12 "$DANA"
  if VIRTUAL_ENV="$DANA" timeout 900 nice -n 10 "$UV" pip install -q "dana==0.6.0.3.post3" pypdf; then touch "$DANA/.ok"
  else echo "Dana install failed or timed out: this release runs the Python mirror"; fi
fi
# Dana imports OpenCV; on a server without libGL the GUI build fails: use the headless build instead
if [ -f "$DANA/.ok" ] && ! "$DANA/bin/python" -c "import cv2" 2>/dev/null; then
  echo "== OpenCV needs libGL here: switching Dana's venv to opencv-python-headless"
  CV="$("$DANA/bin/python" -c "import importlib.metadata as m; print(m.version('opencv-python'))" 2>/dev/null || true)"
  VIRTUAL_ENV="$DANA" "$UV" pip uninstall -q opencv-python || true
  VIRTUAL_ENV="$DANA" nice -n 10 "$UV" pip install -q "opencv-python-headless${CV:+==$CV}"
fi
"$DANA/bin/python" -c "import dana" 2>/dev/null && echo "Dana runtime: importable" || echo "Dana runtime: NOT importable, Python mirror will be used"

if [ ! -f "$UNIT" ]; then
  sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=HumanXai Dana digital engineer (slot %i)
After=network.target
[Service]
User=ubuntu
WorkingDirectory=$BASE/slot-%i/backend
Environment=PYTHONUNBUFFERED=1
Environment=HX_DANA_PYTHON=$DANA/bin/python
ExecStart=$BASE/slot-%i/venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port %i
Restart=on-failure
Nice=10
MemoryMax=700M
[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
fi

ln -sfn "$REL" "$BASE/slot-$IDLE"
sudo systemctl enable -q "humanxai@$IDLE"
sudo systemctl restart "humanxai@$IDLE"
if ! health "$IDLE"; then
  sudo journalctl -u "humanxai@$IDLE" -n 30 --no-pager || true
  echo "NEW SLOT $IDLE FAILED its health check: live slot ${LIVE:-none} untouched"; exit 1
fi
echo "== slot $IDLE healthy; switching nginx"
switch_to "$IDLE"
ensure_site
echo "live: $IDLE ($(basename "$REL")) · previous: ${LIVE:-none} kept running for rollback"

# keep the 5 newest releases plus anything a slot points to
KEEP="$(readlink -f "$BASE"/slot-* 2>/dev/null || true)"
ls -1dt "$BASE"/releases/* | tail -n +6 | while read -r d; do echo "$KEEP" | grep -qx "$d" || rm -rf "$d"; done
rm -f /tmp/humanxai.bundle /tmp/humanxai-dist.tgz
