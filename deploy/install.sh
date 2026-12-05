#!/usr/bin/env bash
# HUFS Test Agent — 클라우드 서버(Ubuntu 22.04 이상) 설치 스크립트
#
# 서버에서 root 로 실행:
#   tar -xzf hufs-test-agent-cloud.tar.gz
#   bash hufs-test-agent/deploy/install.sh
#
# 하는 일
#   1) /opt/hufs-test-agent 에 프로그램을 복사 (다시 실행하면 프로그램만 새로 덮고, 시험 설정·기록은 그대로 둔다)
#   2) 감독관 코드를 새로 만들어 /etc/hufs-test-agent.env 에 저장 (이미 있으면 그대로 쓴다)
#   3) 서버가 켜질 때 자동으로 실행되도록 등록하고 시작 (클라우드 모드, 포트 8780)
# 포트를 바꾸려면:  PORT=8080 bash hufs-test-agent/deploy/install.sh
set -euo pipefail

APP_DIR=/opt/hufs-test-agent
ENV_FILE=/etc/hufs-test-agent.env
UNIT=/etc/systemd/system/hufs-test-agent.service
PORT="${PORT:-8780}"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "root 로 실행해 주세요 (sudo bash $0)"; exit 1; }
for d in server web agent data; do
  [ -d "$SRC/$d" ] || { echo "묶음에 $d 폴더가 없습니다: $SRC"; exit 1; }
done

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 를 설치합니다..."
  if command -v apt-get >/dev/null 2>&1; then apt-get update -y && apt-get install -y python3
  elif command -v dnf >/dev/null 2>&1; then dnf install -y python3
  else echo "python3 를 설치할 수 없습니다. 직접 설치한 뒤 다시 실행해 주세요."; exit 1; fi
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 이상이 필요합니다 (지금: $(python3 -V 2>&1)). Ubuntu 22.04 이상 서버 이미지를 써 주세요."
  exit 1
fi

id hufs >/dev/null 2>&1 || useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin hufs

systemctl stop hufs-test-agent 2>/dev/null || true
mkdir -p "$APP_DIR"
for d in server web agent; do
  rm -rf "${APP_DIR:?}/$d"
  cp -r "$SRC/$d" "$APP_DIR/$d"
done
if [ -d "$APP_DIR/data" ]; then
  echo "기존 시험 설정·기록($APP_DIR/data)은 그대로 둡니다."
else
  cp -r "$SRC/data" "$APP_DIR/data"
fi
chown -R hufs:hufs "$APP_DIR"

if [ ! -f "$ENV_FILE" ]; then
  ( umask 077; printf 'HUFS_PROCTOR_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')" > "$ENV_FILE" )
fi
chmod 600 "$ENV_FILE"

cat > "$UNIT" <<EOF
[Unit]
Description=HUFS Test Agent (cloud mode)
After=network-online.target
Wants=network-online.target

[Service]
User=hufs
Group=hufs
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
Environment=TZ=Asia/Seoul
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONIOENCODING=utf-8
ExecStart=/usr/bin/env python3 $APP_DIR/server/app.py --cloud --host 0.0.0.0 --port $PORT --data $APP_DIR/data
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

# 서버 안의 방화벽이 켜져 있으면 포트를 연다 (네이버 클라우드의 ACG 는 콘솔에서 따로 열어야 한다)
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "$PORT/tcp" >/dev/null
fi
if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port="$PORT/tcp" >/dev/null && firewall-cmd --reload >/dev/null
fi

systemctl daemon-reload
systemctl enable hufs-test-agent >/dev/null 2>&1
systemctl restart hufs-test-agent

up=0
for _ in $(seq 1 20); do
  if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$PORT/api/exam', timeout=2)" >/dev/null 2>&1; then
    up=1
    break
  fi
  sleep 0.5
done
if [ "$up" -ne 1 ]; then
  echo "서버가 뜨지 않았습니다. 아래 기록을 확인해 주세요."
  journalctl -u hufs-test-agent --no-pager -n 30 || true
  exit 1
fi

KEY="$(sed -n 's/^HUFS_PROCTOR_KEY=//p' "$ENV_FILE")"
cat <<EOF

================================================================
 HUFS Test Agent 설치 완료 (포트 $PORT)

   감독관 화면   http://<서버 공인 IP>:$PORT/proctor.html
   학생 접속     http://<서버 공인 IP>:$PORT/
   감독관 코드   $KEY
                 (다시 보려면: cat $ENV_FILE)

 남은 일
   1) 네이버 클라우드 콘솔의 ACG 에서 TCP $PORT 포트를 열어 주세요.
   2) 교실 노트북에서 신호 탐지 중계를 실행하세요:
        python server/station.py --server http://<서버 공인 IP>:$PORT

 상태 보기   systemctl status hufs-test-agent
 기록 보기   journalctl -u hufs-test-agent -f
 끄기        systemctl disable --now hufs-test-agent
================================================================
EOF
