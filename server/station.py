"""HUFS Test Agent — 신호 탐지 중계 (교실 노트북에서 실행)

감독 서버를 클라우드에 올렸을 때(app.py --cloud) 씁니다. 클라우드 서버에는 블루투스·와이파이가 없으므로
시험장에 있는 이 노트북이 주변 신호를 듣고, 결과(감독관 화면에 보일 상태와 알림)만 감독 서버로 보냅니다.
감독 서버를 이 노트북에서 직접 돌릴 때는 필요 없습니다 (그때는 서버가 직접 듣습니다).

실행
  python server/station.py --server http://<감독 서버 주소>:8780
      감독관 코드를 물어봅니다. 환경 변수 HUFS_PROCTOR_KEY 로 미리 줄 수도 있습니다.
  --demo   감독관 화면에 '시연용 가짜 신호' 버튼 표시

이 프로그램은 바깥으로 나가는 요청만 합니다. 감독관 화면의 [기준선 측정]·[감시 시작] 같은 버튼은
감독 서버가 모아 두었다가 이 프로그램이 물어볼 때 건네줍니다. 듣기만 하고 전파를 막거나 연결하지 않습니다.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import signals as SIG  # noqa: E402

EVERY = 1.5                 # 감독 서버와 주고받는 간격(초)
KEEP_EVENTS = 500           # 서버에 못 보낸 알림을 이만큼까지 쌓아 둔다


class Station:
    def __init__(self, server: str, key: str, demo: bool):
        self.url = server.rstrip("/") + "/api/station/sync"
        self.key = key
        self.id = secrets.token_hex(8)          # 이번 실행의 번호 (다시 켜면 서버가 알림 번호를 새로 센다)
        self.host = socket.gethostname()
        self.lock = threading.Lock()            # monitor.lock 을 쥔 채 emit 이 불리므로, 이 잠금 안에서 monitor 를 부르지 않는다
        self.seq = 0
        self.events: list[dict] = []
        self.monitor = SIG.Monitor(self.emit, demo)

    def emit(self, level: str, who: str, text: str):
        with self.lock:
            self.seq += 1
            self.events.append({"seq": self.seq, "level": level, "who": who, "text": text})
            del self.events[:-KEEP_EVENTS]
        mark = {"alert": "경고", "warn": "주의"}.get(level, "    ")
        print(f"[{time.strftime('%H:%M:%S')}] {mark} {who + ' · ' if who else ''}{text}", flush=True)

    def sync(self) -> dict:
        snap = self.monitor.public()
        with self.lock:
            events = list(self.events)
        body = json.dumps({"id": self.id, "host": self.host, "snapshot": snap, "events": events}).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Proctor-Key": self.key})
        with urllib.request.urlopen(req, timeout=8) as r:
            res = json.loads(r.read().decode("utf-8"))
        ack = int(res.get("ack") or 0)
        with self.lock:
            self.events = [e for e in self.events if e["seq"] > ack]
        for c in res.get("commands") or []:
            self.monitor.command(str(c.get("action") or ""), float(c.get("seconds") or 60), str(c.get("addr") or ""))
        return res

    def run(self):
        self.monitor.start()
        up = None                               # None = 아직 모름 / True = 연결됨 / False = 끊김
        while True:
            t0 = time.time()
            try:
                self.sync()
                if up is not True:
                    print(f"[{time.strftime('%H:%M:%S')}] 감독 서버에 연결됨 — 감독관 화면의 '시험장 신호'에서 조작하세요", flush=True)
                up = True
            except urllib.error.HTTPError as e:
                msg = ""
                try:
                    msg = json.loads(e.read().decode("utf-8")).get("error", "")
                except (ValueError, OSError):
                    pass
                if e.code in (400, 403):
                    sys.exit(f"감독 서버가 거절했습니다: {msg or e.code}"
                             + (" (감독관 코드를 확인하세요)" if e.code == 403 else ""))
                if up is not False:
                    print(f"[{time.strftime('%H:%M:%S')}] 감독 서버 오류 ({e.code}) — 계속 다시 시도합니다", flush=True)
                up = False
            except (urllib.error.URLError, OSError, ValueError) as e:
                if up is not False:
                    print(f"[{time.strftime('%H:%M:%S')}] 감독 서버에 연결할 수 없습니다 ({getattr(e, 'reason', e)}) "
                          "— 신호는 계속 듣고, 연결되면 밀린 알림을 보냅니다", flush=True)
                up = False
            time.sleep(max(0.2, EVERY - (time.time() - t0)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", required=True, help="감독 서버 주소. 예: http://1.2.3.4:8780")
    ap.add_argument("--key", default="", help="감독관 코드 (비워 두면 환경 변수 HUFS_PROCTOR_KEY, 없으면 물어봄)")
    ap.add_argument("--demo", action="store_true", help="감독관 화면에 '시연용 가짜 신호' 버튼 표시")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    key = args.key or os.environ.get("HUFS_PROCTOR_KEY", "") or getpass.getpass("감독관 코드: ").strip()
    if not key:
        sys.exit("감독관 코드가 필요합니다.")
    print("=" * 64)
    print(" HUFS Test Agent - 신호 탐지 중계 (교실 노트북)")
    print(f"   감독 서버     {args.server}")
    print("   이 노트북이 주변 블루투스·와이파이를 듣고 결과만 감독 서버로 보냅니다.")
    print("   끝내려면 Ctrl+C")
    print("=" * 64, flush=True)
    try:
        Station(args.server, key, args.demo).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
