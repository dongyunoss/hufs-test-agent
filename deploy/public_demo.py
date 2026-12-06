"""인터넷으로 시연하기 — 이 노트북의 감독 서버에 Cloudflare 임시 공개 주소(https://….trycloudflare.com)를 붙인다.

직접 실행하지 말고 프로젝트 폴더의 run_demo_public.bat 을 실행하세요.

하는 일
  1) 감독 서버를 클라우드 모드로 켭니다 (이 컴퓨터 안에서만 받고, 바깥은 터널로만 들어옴).
     클라우드 모드라서 감독관 화면은 어디서 열든 감독관 코드가 필요합니다.
  2) 이 노트북에서 신호 탐지(블루투스·와이파이)를 켜고 결과를 감독 서버로 보냅니다 (server/station.py).
  3) Cloudflare 임시 터널(tools/cloudflared.exe)을 열어 공개 주소를 받고, 주소와 감독관 코드를 보여 줍니다.
  창을 닫거나 Ctrl+C 를 누르면 셋 다 꺼지고 공개 주소도 사라집니다. 켤 때마다 주소가 바뀝니다.

옵션
  --port 8780        감독 서버 포트 (이 컴퓨터 안에서만 씀)
  --data 폴더        시험 설정·기록 폴더 (기본: 프로젝트의 data)
  --key 코드         감독관 코드를 직접 정함 (12자 이상). 없으면 환경 변수 HUFS_PROCTOR_KEY, 그것도 없으면 새로 만듦
  --no-demo          '시연용 가짜 신호' 버튼을 빼기
  --no-station       이 노트북의 신호 탐지를 켜지 않기
  --no-browser       다 켜진 뒤 감독관 화면을 브라우저로 열지 않기
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def find_cloudflared() -> str | None:
    local = ROOT / "tools" / "cloudflared.exe"
    if local.is_file():
        return str(local)
    return shutil.which("cloudflared")


def port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def make_key() -> str:
    """손으로 치기 쉬운 감독관 코드: 헷갈리는 글자(0 o 1 l i)를 뺀 4글자 × 3묶음 (14자)."""
    abc = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))


def reachable(url: str, timeout: float = 5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def pump(stream, log, found: dict | None = None):
    """자식 프로그램의 출력을 기록 파일로. cloudflared 출력에서는 공개 주소를 찾는다."""
    for raw in iter(stream.readline, b""):
        line = raw.decode("utf-8", "replace")
        log.write(line)
        log.flush()
        if found is not None and "url" not in found:
            m = URL_RE.search(line)
            if m:
                found["url"] = m.group(0)


def main() -> int:
    for out in (sys.stdout, sys.stderr):
        try:
            out.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="이 노트북의 감독 서버를 Cloudflare 임시 공개 주소로 시연합니다.")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--key", default="")
    ap.add_argument("--no-demo", action="store_true")
    ap.add_argument("--no-station", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    cf = find_cloudflared()
    if not cf:
        print("cloudflared 가 없습니다. 아래에서 cloudflared-windows-amd64.exe 를 받아")
        print(f"  {ROOT / 'tools' / 'cloudflared.exe'}  로 저장한 뒤 다시 실행하세요.")
        print("  https://github.com/cloudflare/cloudflared/releases/latest")
        print("  (또는 명령 창에서: winget install --id Cloudflare.cloudflared)")
        return 1
    if not port_free(args.port):
        print(f"포트 {args.port} 를 이미 다른 프로그램이 쓰고 있습니다. 켜 둔 감독 서버(run_server.bat)가 있으면 먼저 끄세요.")
        print(f"(다른 포트로 하려면: run_demo_public.bat --port 8790)")
        return 1
    key = args.key or os.environ.get("HUFS_PROCTOR_KEY", "") or make_key()
    if len(key) < 12:
        print("감독관 코드는 12자 이상이어야 합니다.")
        return 1

    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    env = os.environ | {"PYTHONIOENCODING": "utf-8", "HUFS_PROCTOR_KEY": key}
    local = f"http://127.0.0.1:{args.port}"
    demo = [] if args.no_demo else ["--demo"]
    procs: list[tuple[str, subprocess.Popen]] = []
    found: dict = {}

    def start(name: str, cmd: list[str], want_url: bool = False) -> subprocess.Popen:
        log = open(logs / f"{stamp}_{name}.log", "w", encoding="utf-8")
        p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=pump, args=(p.stdout, log, found if want_url else None), daemon=True).start()
        procs.append((name, p))
        return p

    def stop_all():
        for name, p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for name, p in procs:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()

    print("시연 준비 중입니다. 1분 정도 걸릴 수 있습니다...", flush=True)
    try:
        server = start("server", [sys.executable, str(ROOT / "server" / "app.py"), "--cloud", "--host", "127.0.0.1",
                                  "--port", str(args.port), "--data", args.data] + demo)
        for _ in range(100):
            if reachable(local + "/api/exam", 2) or server.poll() is not None:
                break
            time.sleep(0.3)
        if server.poll() is not None or not reachable(local + "/api/exam"):
            print(f"감독 서버를 켜지 못했습니다. 기록: {logs / (stamp + '_server.log')}")
            return 1
        print("  [1/3] 감독 서버 켜짐 (클라우드 모드)", flush=True)

        if args.no_station:
            print("  [2/3] 신호 탐지 — 켜지 않음 (--no-station)", flush=True)
        else:
            start("station", [sys.executable, str(ROOT / "server" / "station.py"), "--server", local] + demo)
            print("  [2/3] 이 노트북의 신호 탐지 켜짐 (블루투스·와이파이)", flush=True)

        start("tunnel", [cf, "tunnel", "--no-autoupdate", "--url", local], want_url=True)
        t0 = time.time()
        while "url" not in found and time.time() - t0 < 60:
            if procs[-1][1].poll() is not None:
                break
            time.sleep(0.3)
        url = found.get("url")
        if not url:
            print(f"Cloudflare 임시 주소를 받지 못했습니다. 인터넷 연결을 확인하세요. 기록: {logs / (stamp + '_tunnel.log')}")
            return 1
        while time.time() - t0 < 120 and not reachable(url + "/api/exam", 5):   # 새 주소가 퍼지는 데 몇 초 걸린다
            time.sleep(2)
        ok = reachable(url + "/api/exam", 5)
        print("  [3/3] 공개 주소 " + ("열림" if ok else "받음 (아직 열리지 않음 — 잠시 뒤 다시 열어 보세요)"), flush=True)

        line = "=" * 68
        print(f"\n{line}\n HUFS Test Agent - 인터넷 시연 (이 창을 닫으면 끝납니다)\n{line}")
        print(f"   학생 화면      {url}/")
        print(f"   감독관 화면    {url}/proctor.html")
        print(f"   감독관 코드    {key}")
        print(f"   서비스 소개    {url}/intro.html")
        print("   도우미 프로그램 학생 화면의 [프로그램 내려받기] → 받은 exe 를 이름 그대로 실행 (Windows)")
        print("   신호 탐지      " + ("이 노트북에서 듣는 중" + (" · 감독관 화면에 '시연용 가짜 신호' 버튼 있음" if demo else "")
                                  if not args.no_station else "꺼짐"))
        print(line)
        print(" 알아 둘 것")
        print("  - 주소는 켤 때마다 바뀝니다. 주소를 아는 사람은 누구나 학생으로 입장할 수 있습니다.")
        print("  - 휴대폰·Mac 으로 학생 화면을 보여 주려면 감독관 화면 [시험 설정]에서")
        print("    '도우미 프로그램 필수'와 '전체 화면 고정'을 끄세요 (도우미 프로그램은 Windows 전용).")
        print("  - 도우미 프로그램은 금지 프로그램을 실제로 끕니다. 시연 PC 에서는 [시험 설정]의 금지 목록을 먼저 확인하세요.")
        print(f"  - 기록: {logs}")
        print(f"{line}\n 끝내려면 Ctrl+C 또는 이 창 닫기\n", flush=True)
        (logs / "public_demo_address.txt").write_text(
            f"학생 화면    {url}/\n감독관 화면  {url}/proctor.html\n감독관 코드  {key}\n", encoding="utf-8")
        if not args.no_browser:
            webbrowser.open(url + "/proctor.html")

        while True:
            for name, p in procs:
                if p.poll() is not None:
                    what = {"server": "감독 서버", "station": "신호 탐지", "tunnel": "Cloudflare 터널"}[name]
                    print(f"\n{what}가 멈췄습니다 (기록: {logs / (stamp + '_' + name + '.log')}). 모두 끕니다.")
                    return 1
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n끄는 중입니다...")
        return 0
    finally:
        stop_all()
        try:
            (logs / "public_demo_address.txt").unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
