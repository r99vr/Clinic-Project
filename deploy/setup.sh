#!/bin/bash
# One-time server setup (Ubuntu 24.04). Safe to run again: it keeps .env and the key.
#   curl -fsSL https://raw.githubusercontent.com/r99vr/Clinic-Project/main/deploy/setup.sh -o setup.sh
#   sudo bash setup.sh
set -euo pipefail

REPO=https://github.com/r99vr/Clinic-Project.git
APP_DIR=/opt/clinic
DEPLOY_HOME=/home/deploy

[[ $EUID -eq 0 ]] || { echo "شغّل السكربت كذا: sudo bash setup.sh"; exit 1; }
[[ -t 0 ]] || { echo "السكربت يحتاج يسألك كم سؤال، فشغّله من نافذة الأوامر مباشرة."; exit 1; }

say() { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
random() { openssl rand -hex "$1"; }

say "١/٥ تثبيت Docker"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq docker.io docker-compose-v2 git curl openssl cron >/dev/null
systemctl enable --now docker >/dev/null 2>&1

# Small servers run out of memory without swap.
if [[ -z $(swapon --show) ]]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

say "٢/٥ تنزيل المشروع"
id deploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash deploy
usermod -aG docker deploy
if [[ ! -d $APP_DIR/.git ]]; then
  install -d -o deploy -g deploy "$APP_DIR"
  sudo -u deploy git clone --quiet "$REPO" "$APP_DIR"
fi

say "٣/٥ الإعدادات"
IP=$(curl -fsS --max-time 10 https://checkip.amazonaws.com)
ENV_FILE=$APP_DIR/.env
if [[ -f $ENV_FILE ]]; then
  echo "ملف .env موجود، ما راح أغيّره."
else
  echo "عنوان السيرفر: $IP"
  while :; do
    read -rp "اكتب الدومين (مثال: my-clinic.duckdns.org): " DOMAIN
    DOMAIN=${DOMAIN#http*://}; DOMAIN=${DOMAIN%%/*}; DOMAIN=${DOMAIN,,}
    [[ $DOMAIN =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || { echo "الاسم مو صحيح، جرّب مرة ثانية."; continue; }
    if [[ " $(getent ahostsv4 "$DOMAIN" | awk '{print $1}' | tr '\n' ' ') " == *" $IP "* ]]; then break; fi
    echo "الدومين $DOMAIN ما يأشر على $IP. عدّل العنوان في DuckDNS، انتظر دقيقة، وجرّب مرة ثانية."
  done

  # Typed keys stay hidden and go straight into .env.
  ask_secret() { # name, prompt
    local v=
    while [[ -z $v ]]; do
      read -rsp "$2 (ما راح يظهر وأنت تلصقه، هذا طبيعي): " v; echo
      v=${v//[[:space:]]/}
    done
    printf -v "$1" '%s' "$v"
  }
  # Try each key now, so a typo shows up here and not as a failed deploy.
  # curl reads them from stdin, which keeps them out of the process list.
  bot_ok() { curl -fsS --max-time 15 -K - <<<"url = \"https://api.telegram.org/bot$1/getMe\"" >/dev/null 2>&1; }
  deepseek_ok() {
    curl -fsS --max-time 15 -K - https://api.deepseek.com/models <<<"header = \"Authorization: Bearer $1\"" >/dev/null 2>&1
  }
  while :; do
    ask_secret BOT_TOKEN "الصق توكن البوت من BotFather"
    [[ $BOT_TOKEN =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] && bot_ok "$BOT_TOKEN" && { echo "التوكن شغّال."; break; }
    echo "تيليقرام ما قبل التوكن. انسخه من BotFather كامل وجرّب مرة ثانية."
  done
  while :; do
    ask_secret DEEPSEEK_KEY "الصق مفتاح DeepSeek"
    [[ $DEEPSEEK_KEY =~ ^[A-Za-z0-9_-]+$ ]] && deepseek_ok "$DEEPSEEK_KEY" && { echo "المفتاح شغّال."; break; }
    echo "DeepSeek ما قبل المفتاح. انسخه كامل وجرّب مرة ثانية."
  done
  while :; do
    read -rp "رقمك في تيليقرام لتنبيهات المدير، تلقاه من @userinfobot (Enter للتخطي): " MANAGER_ID
    [[ -z $MANAGER_ID || $MANAGER_ID =~ ^-?[0-9]+$ ]] && break
    echo "لازم يكون رقم بس."
  done

  DB_PASS=$(random 24)
  (umask 077; cat >"$ENV_FILE" <<EOF
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
IMAGE_TAG=none
POSTGRES_USER=clinic
POSTGRES_PASSWORD=$DB_PASS
POSTGRES_DB=clinic
DATABASE_URL=postgresql+psycopg://clinic:$DB_PASS@db:5432/clinic
CLINIC_TIMEZONE=Asia/Riyadh
LLM_MODEL=deepseek:deepseek-flash
DEEPSEEK_API_KEY=$DEEPSEEK_KEY
TELEGRAM_BOT_TOKEN=$BOT_TOKEN
TELEGRAM_WEBHOOK_SECRET=$(random 24)
MANAGER_TELEGRAM_CHAT_ID=$MANAGER_ID
GOOGLE_REVIEW_URL=https://g.page/r/example/review
DASHBOARD_TOKEN=$(random 8)
SITE_ADDRESS=$DOMAIN
PUBLIC_BASE_URL=https://$DOMAIN
RECEPTION_MAX_MESSAGES_PER_HOUR=30
PYDANTIC_AI_NO_BANNER=1
PYDANTIC_AI_NO_VERSION_CHECK=1
EOF
  )
  # An empty value would not parse as a number.
  [[ -n $MANAGER_ID ]] || sed -i '/^MANAGER_TELEGRAM_CHAT_ID=$/d' "$ENV_FILE"
  chown deploy:deploy "$ENV_FILE"
fi

say "٤/٥ مفتاح النشر والنسخ الاحتياطي"
KEY=$DEPLOY_HOME/deploy_key
install -d -m 700 -o deploy -g deploy "$DEPLOY_HOME/.ssh"
[[ -f $KEY ]] || ssh-keygen -q -t ed25519 -N '' -C github-actions -f "$KEY"
# This key can only run the deploy script: no shell, no port forwarding.
echo "restrict,command=\"/bin/bash $APP_DIR/deploy/deploy.sh\" $(cat "$KEY.pub")" >"$DEPLOY_HOME/.ssh/authorized_keys"
chown deploy:deploy "$DEPLOY_HOME/.ssh/authorized_keys"
chmod 600 "$DEPLOY_HOME/.ssh/authorized_keys" "$KEY"

cat >/etc/cron.daily/clinic-backup <<'EOF'
#!/bin/bash
# Daily database dump; keeps the last 7.
set -euo pipefail
umask 077
mkdir -p /var/backups/clinic
cd /opt/clinic
out=/var/backups/clinic/$(date +%F).sql.gz
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip >"$out.tmp"
mv "$out.tmp" "$out"
ls -1t /var/backups/clinic/*.sql.gz | tail -n +8 | xargs -r rm --
EOF
chmod 755 /etc/cron.daily/clinic-backup

say "٥/٥ جاهز!"
DEPLOY_CONFIG=$(printf 'HOST=%s\nHOST_KEY=%s\n%s\n' "$IP" \
  "$(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)" "$(cat "$KEY")" | base64 -w0)
cat <<EOF

رابط اللوحة:       https://$(sed -n 's/^SITE_ADDRESS=//p' "$ENV_FILE")
كلمة سر اللوحة:    $(sed -n 's/^DASHBOARD_TOKEN=//p' "$ENV_FILE")   (احفظها عندك)

باقي خطوة: انسخ السطر الطويل اللي بين الخطين كامل، وحطه في GitHub
كـ secret جديد اسمه DEPLOY_CONFIG. لا ترسله لأحد ولا تلصقه في أي محادثة.
https://github.com/r99vr/Clinic-Project/settings/secrets/actions/new
--------------------------------------------------------------------------------
$DEPLOY_CONFIG
--------------------------------------------------------------------------------
EOF
