"""HUFS Test Agent — 감독 서버

eClass 시험에서 AI를 몰래 쓰는 세 가지 길을 막는 시험 감독 도구의 서버입니다.
  1) 화면 이탈 방지       : 학생 시험 화면(web/exam.html)이 이탈을 감지해 문제를 가리고 여기로 알림
  2) 백그라운드 프로그램 차단 : 학생 PC의 도우미 프로그램(agent/hufs_test_agent.py)이 여기로 보고
  3) 신호 탐지            : 이 서버가 돌아가는 감독관 노트북이 블루투스·와이파이를 탐지 (signals.py)

실행
  python server/app.py                    학생 PC 접속 허용 (포트 8780)
  python server/app.py --host 127.0.0.1   이 컴퓨터에서만 (혼자 시연할 때)
  python server/app.py --demo             감독관 화면에 '시연용 가짜 신호' 버튼 표시
  python server/app.py --cloud            클라우드 서버에 올릴 때 (아래 '클라우드 모드')

주소
  학생      http://<이 컴퓨터 주소>:8780/
  감독관    http://localhost:8780/proctor.html   (다른 컴퓨터에서는 실행 창에 나오는 감독관 코드 필요)

클라우드 모드 (--cloud)
  - 감독관 화면은 어디서 열든 감독관 코드가 필요하다 (12자 이상. 환경 변수 HUFS_PROCTOR_KEY 또는 --proctor-code).
  - 한 교실의 PC가 모두 같은 공인 주소로 보이므로, 도우미 프로그램을 '같은 주소'로 짝짓지 않는다 (번호·연결 코드로만).
  - 클라우드 서버에는 블루투스·와이파이가 없으므로 신호 탐지는 교실 노트북의 server/station.py 가 하고 결과만 보낸다.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import json
import os
import re
import secrets
import shutil
import socket
import statistics
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
import urllib.request

EVIDENCE_MAX_BYTES = 100_000_000      # 소명 자료 한 개의 최대 크기(디코딩 후). 화면 기록 zip 포함
EVIDENCE_LABEL = {"typing": "답안 타이핑 이력", "screen": "화면 기록"}


def safe_name(s: str) -> str:
    """폴더·파일 이름으로 쓸 수 있게 다듬는다 (학번 등)."""
    out = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(s))
    return out[:40] or "x"


def ev_public(ev: dict) -> dict:
    """소명 자료 상태를 화면에 보여 줄 만큼만 추린다 (파일 내용·경로는 빼고)."""
    return {"requested": ev["requested"], "reason": ev["reason"], "declined": ev["declined"],
            "screenWanted": bool(ev.get("screenWanted")), "screenError": ev.get("screenError", ""),
            "submitted": {k: {"at": v["at"], "bytes": v["bytes"], "filename": v["filename"]}
                          for k, v in ev["submitted"].items()}}

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
WEB = BASE / "web"
AGENT_PY = BASE / "agent" / "hufs_test_agent.py"
AGENT_EXE = BASE / "agent" / "HUFS-Test-Agent.exe"     # build_agent_exe.bat 으로 만든다. 없으면 .py 만 내려 준다


def agent_exe_name(host: str, proto: str = "") -> str:
    """내려받는 exe 의 파일 이름에 '학생이 지금 접속한 주소'를 적는다 → 실행하면 주소를 넣지 않아도 이 서버로 연결된다.
       192.168.0.5:8780 → HUFS-Test-Agent_192.168.0.5_8780.exe   (https 면 HUFS-Test-Agent_https_주소_443.exe)
       주소가 이름에 넣을 수 없는 모양이면 그냥 HUFS-Test-Agent.exe (실행할 때 주소를 묻는다)."""
    m = re.fullmatch(r"([A-Za-z0-9](?:[A-Za-z0-9.\-]{0,200}[A-Za-z0-9])?)(?::(\d{1,5}))?", host.strip())
    if not m:
        return "HUFS-Test-Agent.exe"
    https = proto.strip().lower() == "https"
    port = int(m.group(2) or (443 if https else 80))
    if not 1 <= port <= 65535:
        return "HUFS-Test-Agent.exe"
    return f"HUFS-Test-Agent_{'https_' if https else ''}{m.group(1).lower()}_{port}.exe"


sys.path.insert(0, str(HERE))
import signals as SIG  # noqa: E402

VERSION = "0.2.0"
ONLINE_MS = 12_000            # 학생 화면: 이 안에 신호가 오면 '접속 중'
AGENT_ONLINE_MS = 8_000       # 도우미 프로그램: 이 안에 보고가 오면 '연결됨'
LONG_AWAY_MS = 20_000         # 이만큼 계속 화면 밖이면 한 번 더 알림
TIMELINE_MAX = 3000
# 자리 위치 찾기: 감독관 노트북이 잡은 의심 기기의 신호 세기를 학생 PC 도우미들이 재고, 가장 세게 들은 자리를 찾는다
RADIO_FRESH_MS = 30_000       # 학생 PC가 잰 세기는 이 안의 것만 쓴다
RADIO_KEEP = 4                # 자리마다 최근 몇 번 잰 값의 중간값을 쓰나 (세기는 순간마다 5~10dB 흔들린다)
RADIO_SURE_DB = 6             # 가장 센 자리가 다음 자리보다 이만큼(dB) 세야 '그 자리 근처'. 아니면 '두 자리 중 하나'
RADIO_MAX = 12                # 한 번에 학생 PC에 재 달라고 하는 기기 수
RADIO_SAY_MS = 300_000        # 같은 종류의 기기·같은 자리 위치 알림은 5분에 한 번 (블루투스 주소가 바뀌어도 되풀이하지 않게)

DEFAULT_EXAM = {
    "title": "컴퓨터 개론 중간고사 (예시)",
    "minutes": 30,
    "agentRequired": True,        # 도우미 프로그램이 연결돼야 시험 시작 가능
    "fullscreenRequired": True,   # 시험 화면을 전체 화면으로 고정
    "questions": [
        {"type": "radio", "points": 2, "text": "다음 중 운영체제(OS)의 역할로 알맞지 않은 것은?",
         "choices": ["프로세스 관리", "메모리 관리", "파일 시스템 관리", "웹 페이지 디자인"], "answer": "4"},
        {"type": "checkbox", "points": 3, "text": "다음 중 입력 장치를 모두 고르시오.",
         "choices": ["키보드", "모니터", "마우스", "스피커", "마이크"], "answer": "1 3 5"},
        {"type": "radio", "points": 2, "text": "1바이트(byte)는 몇 비트(bit)인가?",
         "choices": ["4비트", "8비트", "16비트", "32비트"], "answer": "2"},
        {"type": "radio", "points": 2, "text": "인터넷에서 도메인 이름(예: hufs.ac.kr)을 IP 주소로 바꿔 주는 것은?",
         "choices": ["HTTP", "DNS", "FTP", "SMTP"], "answer": "2"},
        {"type": "text", "points": 3, "text": "10진수 13을 2진수로 쓰시오.", "answer": "1101"},
        {"type": "textarea", "points": 5,
         "text": "시험에서 인공지능 도구를 몰래 쓰면 안 되는 이유를 자신의 생각으로 3문장 이내로 쓰시오."},
    ],
}


def _rule(rid, name, category, exe=(), product=(), window=()):
    return {"id": rid, "name": name, "category": category, "exe": list(exe), "product": list(product),
            "window": list(window), "enabled": True}


# 시험 중 막을 프로그램. 감독관 화면 [시험 설정]에서 켜고 끄거나 추가할 수 있다.
#   exe     실행 파일 이름 (이름을 바꿔도 파일 속 '원본 파일 이름'이 같으면 잡는다)
#   product 파일 속 '제품 이름'
#   window  브라우저 창 제목에 들어 있는 낱말 — 끄지 않고 알리기만 한다
DEFAULT_FORBIDDEN = [
    _rule("chatgpt", "ChatGPT", "AI 프로그램", ["chatgpt.exe"], ["chatgpt"]),
    _rule("claude", "Claude", "AI 프로그램", ["claude.exe"], ["claude"]),
    _rule("copilot", "Microsoft Copilot", "AI 프로그램", ["copilot.exe"], ["microsoft copilot"]),
    _rule("perplexity", "Perplexity", "AI 프로그램", ["perplexity.exe"], ["perplexity"]),
    _rule("anydesk", "AnyDesk", "원격 제어", ["anydesk.exe"], ["anydesk"]),
    _rule("teamviewer", "TeamViewer", "원격 제어", ["teamviewer.exe", "teamviewer_desktop.exe", "tv_w32.exe", "tv_x64.exe"], ["teamviewer"]),
    _rule("crd", "Chrome 원격 데스크톱", "원격 제어", ["remoting_host.exe", "remoting_desktop.exe"]),
    _rule("rustdesk", "RustDesk", "원격 제어", ["rustdesk.exe"]),
    _rule("mstsc", "원격 데스크톱 연결", "원격 제어", ["mstsc.exe"]),
    _rule("obs", "OBS Studio", "화면 녹화·공유", ["obs64.exe", "obs32.exe", "obs.exe"], ["obs studio"]),
    _rule("bandicam", "반디캠", "화면 녹화·공유", ["bdcam.exe"]),
    _rule("zoom", "Zoom", "화면 녹화·공유", ["zoom.exe"]),
    _rule("snip", "캡처 도구", "화면 녹화·공유", ["snippingtool.exe"]),
    _rule("kakaotalk", "카카오톡", "메신저", ["kakaotalk.exe"], ["kakaotalk"]),
    _rule("discord", "Discord", "메신저", ["discord.exe"], ["discord"]),
    _rule("slack", "Slack", "메신저", ["slack.exe"]),
    _rule("telegram", "Telegram", "메신저", ["telegram.exe"]),
    _rule("line", "LINE", "메신저", ["line.exe"]),
    _rule("teams", "Microsoft Teams", "메신저", ["ms-teams.exe", "teams.exe"]),
    _rule("web-ai", "AI 웹사이트 창", "AI 웹사이트 창", window=["chatgpt", "claude", "gemini", "copilot", "perplexity", "뤼튼", "wrtn", "deepseek"]),
]


def now_ms() -> int:
    return int(time.time() * 1000)


def hms(ms: int | None = None) -> str:
    return dt.datetime.fromtimestamp((ms or now_ms()) / 1000).strftime("%H:%M:%S")


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))        # 실제로 보내지 않는다. 바깥으로 나가는 주소만 알아냄
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def clip(v, n: int) -> str:
    return str(v if v is not None else "")[:n]


QUESTION_TYPES = ("radio", "checkbox", "text", "textarea")    # 하나 고르기 / 여러 개 고르기 / 단답형 / 서술형
QUESTIONS_MAX = 100


def clean_questions(raw) -> list[dict]:
    """감독관 화면 [문항 편집]에서 보낸 문항을 검사해 exam.json 에 넣을 모양으로 다듬는다.
       잘못된 곳이 있으면 '몇 번 문항의 무엇'인지 알려 주며 거절한다 (Refuse)."""
    if not isinstance(raw, list) or not raw:
        raise Refuse(400, "문항을 하나 이상 넣어 주세요.")
    if len(raw) > QUESTIONS_MAX:
        raise Refuse(400, f"문항은 {QUESTIONS_MAX}개까지 넣을 수 있습니다.")
    out = []
    for i, q in enumerate(raw, 1):
        def bad(msg):
            raise Refuse(400, f"{i}번 문항: {msg}", question=i)
        if not isinstance(q, dict):
            bad("형식이 올바르지 않습니다.")
        typ = q.get("type")
        if typ not in QUESTION_TYPES:
            bad("문항 유형을 골라 주세요.")
        text = clip(q.get("text"), 2000).strip()
        if not text:
            bad("문제를 입력해 주세요.")
        try:
            points = int(q.get("points"))
        except (TypeError, ValueError):
            points = 0
        if not 1 <= points <= 100:
            bad("배점은 1~100점으로 넣어 주세요.")
        item = {"type": typ, "points": points, "text": text}
        answer = clip(q.get("answer"), 200).strip()
        if typ in ("radio", "checkbox"):
            if not isinstance(q.get("choices"), list):
                bad("보기를 넣어 주세요.")
            choices = [clip(c, 300).strip() for c in q["choices"]]
            if not 2 <= len(choices) <= 10:
                bad("보기는 2~10개로 넣어 주세요.")
            if not all(choices):
                bad("내용이 빈 보기가 있습니다. 내용을 넣거나 그 보기를 지워 주세요.")
            picks = answer.split()
            if not all(p.isascii() and p.isdigit() and 1 <= int(p) <= len(choices) for p in picks):
                bad("정답으로 표시한 보기가 올바르지 않습니다.")
            nums = sorted({int(p) for p in picks})
            if typ == "radio" and len(nums) > 1:
                bad("하나 고르기 문항은 정답을 하나만 표시할 수 있습니다.")
            item["choices"] = choices
            if nums:                                    # 정답을 표시하지 않은 문항은 자동 채점에서 빠진다
                item["answer"] = " ".join(str(n) for n in nums)
        elif typ == "text" and answer:
            item["answer"] = answer
        out.append(item)                                # 서술형(textarea)은 정답 없이 저장 → 사람이 채점
    return out


class Refuse(Exception):
    """요청을 거절할 때: (HTTP 코드, 학생에게 보일 설명)"""

    def __init__(self, code: int, msg: str, **extra):
        super().__init__(msg)
        self.code, self.msg, self.extra = code, msg, extra


# ====================================================================== 신호 중계 (클라우드 모드)
SIG_EMPTY = {"mode": "off", "baselineEnd": 0, "seatedEnd": 0, "rounds": 0, "errors": {"ble": "", "wifi": ""},
             "last": {}, "demo": False, "baseline": {"at": 0, "ble": 0, "wifi": 0, "phoneBle": 0},
             "seated": None, "suspects": []}


class RelayMonitor:
    """클라우드 모드에서 SIG.Monitor 자리에 들어간다.

    클라우드 서버에는 블루투스·와이파이가 없으므로 신호 탐지는 교실 노트북(server/station.py)이 하고,
    여기는 그 결과(화면에 보일 상태 + 알림)를 받아 두었다가 감독관 화면에 그대로 보여 준다.
    감독관이 누른 버튼(기준선·감시 등)은 모아 두었다가 교실 노트북이 다음에 물어볼 때 건넨다.
    SIG.Monitor 와 마찬가지로 APP.lock 을 쥔 채로 부르지 않는다 (emit 이 APP.lock 을 쓴다).
    """
    STALE_MS = 8_000            # 이만큼 소식이 없으면 '연결 끊김'
    CMD_TTL_MS = 15_000         # 이보다 오래된 명령은 버린다

    def __init__(self, emit):
        self.emit = emit
        self.lock = threading.Lock()
        self.snap: dict | None = None
        self.last_seen = 0
        self.station = {"id": "", "host": ""}
        self.acked = 0              # 교실 노트북이 보낸 알림 중 여기까지 받았다 (같은 알림을 두 번 적지 않게)
        self.cmds: list[dict] = []
        self.online = False

    def command(self, action: str, seconds: float = 60, addr: str = ""):
        """연결된 교실 노트북에 전할 명령을 쌓는다. 연결돼 있지 않으면 False."""
        with self.lock:
            t = now_ms()
            if t - self.last_seen > self.STALE_MS:
                return False
            self.cmds.append({"action": action, "seconds": seconds, "addr": addr, "t": t})
        return True

    def sync(self, d: dict) -> dict:
        """교실 노트북이 1~2초마다 부른다: 상태·알림을 받고, 쌓인 명령을 돌려준다."""
        t, events = now_ms(), []
        with self.lock:
            sid = clip(d.get("id"), 40)
            if sid != self.station["id"]:                   # 교실 노트북 프로그램을 다시 켰다
                self.station, self.acked = {"id": sid, "host": clip(d.get("host"), 40)}, 0
            came_back, self.online, self.last_seen = not self.online, True, t
            if isinstance(d.get("snapshot"), dict):
                self.snap = d["snapshot"]
            for e in d.get("events") or []:
                if isinstance(e, dict) and isinstance(e.get("seq"), int) and e["seq"] > self.acked:
                    self.acked = e["seq"]
                    events.append(e)
            cmds = [{k: c[k] for k in ("action", "seconds", "addr")} for c in self.cmds if t - c["t"] < self.CMD_TTL_MS]
            self.cmds, ack, host = [], self.acked, self.station["host"]
        if came_back:
            self.emit("info", "", f"교실 노트북의 신호 탐지 프로그램 연결됨 (PC 이름 {host or '?'})")
        for e in events:
            self.emit(e.get("level") if e.get("level") in ("info", "warn", "alert") else "info",
                      clip(e.get("who"), 80), clip(e.get("text"), 500))
        return {"ack": ack, "commands": cmds}

    def public(self) -> dict:
        lost = False
        with self.lock:
            fresh = now_ms() - self.last_seen <= self.STALE_MS
            if self.online and not fresh:
                self.online, lost = False, True
            def fits(k, v):                                 # 화면이 기대하는 모양만 받는다
                if k == "seated":
                    return v is None or isinstance(v, dict)
                return k in SIG_EMPTY and isinstance(v, type(SIG_EMPTY[k]))
            out = SIG_EMPTY | {k: v for k, v in (self.snap or {}).items() if fits(k, v)}
            if out["mode"] not in ("off", "baseline", "seated", "watch"):
                out["mode"] = "off"
            out["baseline"] = SIG_EMPTY["baseline"] | out["baseline"]
            out["errors"] = SIG_EMPTY["errors"] | out["errors"]
            out["suspects"] = [s for s in out["suspects"] if isinstance(s, dict)][:40]
            if not fresh:                                   # 마지막으로 받은 내용은 남겨 두되 '꺼짐'으로 보인다
                out["mode"] = "off"
                out["suspects"] = [s | {"live": False} for s in out["suspects"]]
                out["errors"] = {"ble": "교실 노트북의 신호 탐지 프로그램이 연결되지 않았습니다.", "wifi": ""}
            out["station"] = {"online": fresh, "host": self.station["host"], "lastSeen": self.last_seen}
        if lost:
            self.emit("warn", "", "교실 노트북의 신호 탐지 프로그램 연결이 끊겼습니다")
        return out


# ====================================================================== 학생 PC 가 듣는 신호 (클라우드 모드, 교실 노트북이 없을 때)
SCOUT_KEY = re.compile(r"[bw]-[0-9a-f]{16}")
SCOUT_KINDS = {"ble": {"glasses", "earbuds"}, "wifi": {"hotspot", "hotspot?"}}
SCOUT_WHY_NAME = {"glasses": "기기 이름이 AI 글라스 이름 모양", "earbuds": "기기 이름이 이어폰 이름 모양"}
SCOUT_WHY_WIFI = "와이파이 이름이 휴대폰 핫스팟 모양 (iPhone·Galaxy 등)"
# 도우미가 보낸 '까닭'은 이 목록에 있는 것만 그대로 쓴다 (학생 PC 가 보낸 아무 글이나 감독관 화면에 띄우지 않게)
SCOUT_WHY_OK = ({f"블루투스 제조사 번호 0x{c:04X} {n}" for c, n in SIG.GLASSES_COMPANY.items()}
                | {"Apple 근접 페어링 신호 (AirPods·Beats 계열 이어폰)",
                   "Fast Pair 신호 (이어폰·헤드폰·워치 등 블루투스 액세서리)",
                   "임의 주소(휴대폰 핫스팟에 흔함)", SCOUT_WHY_WIFI} | set(SCOUT_WHY_NAME.values()))
SCOUT_WINDOW_MS = 13_000      # 한 바퀴(10초)에 쓰는 학생 PC 보고: 이 안에 온 것만


class HelperMonitor(SIG.Monitor):
    """교실 노트북 없이, 학생 PC 도우미들이 들은 '의심 기기'를 모아 SIG.Monitor 의 판단에 그대로 넣는다
    (지나가는 신호 거르기, 착석 기준선, 시험 중 새로 켜짐, 5분 되풀이 줄이기).

    도우미는 AI 글라스·무선 이어폰·휴대폰 핫스팟으로 분류된 것만 보낸다: 종류, 까닭, 세기, 그리고 이 서버가 준
    값으로 가린 주소(되돌릴 수 없음). 기기 이름·와이파이 이름, 그 밖의 주변 기기 목록은 받지 않는다.
    휴대폰으로 보이는 블루투스는 개수만 받는다. 빈 교실 기준선은 학생 PC 가 켜지기 전이라 잴 수 없다.
    """

    def __init__(self, emit, demo: bool):
        super().__init__(emit, demo)
        self.salt = secrets.token_hex(8)        # 도우미가 기기 주소를 가릴 때 쓰는 값 (서버를 켤 때마다 바뀜)
        self.heard_lock = threading.Lock()      # emit 을 부르는 동안에는 쥐지 않는다 (APP.lock 과 엇갈리지 않게)
        self.heard: dict[str, dict] = {}        # 도우미 → 마지막으로 보낸 의심 기기
        self.listening = 0

    def take(self, agent_id: str, data, t: int) -> list[dict]:
        """도우미 하나가 보낸 의심 기기 목록을 받아 둔다. 말이 되는 것만 남기고, 남긴 것을 돌려준다 (자리 찾기용)."""
        if not isinstance(data, dict):
            return []
        items = []
        for src in ("ble", "wifi"):
            for x in (data.get(src) or [])[:30] if isinstance(data.get(src), list) else []:
                if not isinstance(x, dict):
                    continue
                k, kind, v = str(x.get("k") or ""), x.get("kind"), x.get("v")
                if not SCOUT_KEY.fullmatch(k) or k[0] != src[0] or kind not in SCOUT_KINDS[src]:
                    continue
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    continue
                if not (-127 <= v <= 0 if src == "ble" else 0 <= v <= 100):
                    continue
                why = x.get("why") if x.get("why") in SCOUT_WHY_OK else "학생 PC가 들은 의심 신호"
                items.append({"src": src, "k": k, "kind": kind, "why": why, "v": int(v)})
        phones = data.get("phoneBle")
        phones = phones if isinstance(phones, int) and not isinstance(phones, bool) and 0 <= phones <= 300 else 0
        with self.heard_lock:
            self.heard[agent_id] = {"t": t, "items": items, "phoneBle": phones}
        return items

    def collect(self, t: int):
        """이번 바퀴에 학생 PC 들이 보낸 것을 합친다: 같은 기기는 가장 센 값 하나로."""
        with self.heard_lock:
            for a in [a for a, h in self.heard.items() if t - h["t"] > 60_000]:
                del self.heard[a]
            fresh = [h for h in self.heard.values() if t - h["t"] <= SCOUT_WINDOW_MS]
        self.listening = len(fresh)
        ble: dict[str, dict] = {}
        wifi: dict[str, dict] = {}
        for h in fresh:
            for x in h["items"]:
                into = ble if x["src"] == "ble" else wifi
                if x["k"] not in into or x["v"] > into[x["k"]]["v"]:
                    into[x["k"]] = x
        ble_l = [{"address": k, "name": "", "rssi": x["v"], "kind": x["kind"], "why": x["why"]} for k, x in ble.items()]
        wifi_l = [{"bssid": k, "ssid": "", "signal": x["v"], "kind": x["kind"], "why": x["why"]} for k, x in wifi.items()]
        # 휴대폰류 블루투스는 개수만 온다. 같은 휴대폰을 여러 PC 가 들으므로 더하지 않고 가장 큰 값을 쓴다
        phones = max((h["phoneBle"] for h in fresh), default=0)
        ble_l += [{"address": f"phone-{i}", "name": "", "rssi": -90, "kind": "phone", "why": ""} for i in range(phones)]
        return ble_l, wifi_l

    def run(self):
        while True:
            if self.mode == "off":
                time.sleep(0.5)
                continue
            time.sleep(SIG.INTERVAL)                # 학생 PC 들이 한 바퀴 듣는 동안
            if self.mode == "off":
                continue
            ble, wifi = self.collect(now_ms())
            if self.fake_until > now_ms():
                ble.append({"address": "FA:KE:00:00:00:01", "name": "Ray-Ban Meta (시연)", "rssi": -57,
                            "kind": "glasses", "why": "블루투스 제조사 번호 0x0D53 Luxottica (Ray-Ban·Oakley Meta)"})
                ble.append({"address": "FA:KE:00:00:00:03", "name": "AirPods (시연)", "rssi": -66,
                            "kind": "earbuds", "why": "Apple 근접 페어링 신호 (AirPods·Beats 계열 이어폰)"})
                wifi.append({"ssid": "홍길동의 iPhone (시연)", "bssid": "fa:ke:00:00:00:02", "signal": 72,
                             "kind": "hotspot", "why": "와이파이 이름 '홍길동의 iPhone'"})
            try:
                self.process(ble, "", wifi, "")
            except Exception as e:  # noqa: BLE001
                self.emit("warn", "", f"신호 처리 오류: {e}")

    def public(self) -> dict:
        return super().public() | {"helpers": {"listening": self.listening}}


class CloudMonitor:
    """클라우드 모드의 신호 탐지. 교실 노트북(station.py)이 연결돼 있으면 그쪽이 듣고(RelayMonitor),
    아니면 학생 PC 도우미들이 듣는다(HelperMonitor). 시험을 시작하면 학생 PC 쪽 감시는 저절로 켜진다."""

    def __init__(self, emit, demo: bool):
        self.relay = RelayMonitor(emit)
        self.helpers = HelperMonitor(emit, demo)
        self.helpers.start()

    def station_on(self) -> bool:
        return now_ms() - self.relay.last_seen <= RelayMonitor.STALE_MS

    def helper_mode(self) -> bool:
        return not self.station_on()

    def public(self) -> dict:
        if self.station_on():
            return self.relay.public()
        if self.relay.online:
            self.relay.public()                 # 교실 노트북이 막 끊겼으면 그 사실을 기록에 남긴다
        return self.helpers.public()

    def command(self, action: str, seconds: float = 60, addr: str = ""):
        if self.station_on():
            return self.relay.command(action, seconds, addr)
        if action == "seated" and self.helpers.mode == "off":
            self.helpers.command("watch")       # 시험 시작: 학생 PC 로 들을 때는 감독관이 켜지 않아도 감시한다
        self.helpers.command(action, seconds, addr)
        return True

    def sync(self, d: dict) -> dict:
        return self.relay.sync(d)


# ====================================================================== 상태
class App:
    def __init__(self, data: Path, demo: bool, host: str, port: int, code: str, cloud: bool = False):
        self.lock = threading.RLock()
        self.data, self.demo, self.host, self.port, self.code, self.cloud = data, demo, host, port, code, cloud
        data.mkdir(parents=True, exist_ok=True)
        self.cfg_path = data / "exam.json"
        self.rules_path = data / "forbidden.json"
        if not self.cfg_path.exists():
            self.cfg_path.write_text(json.dumps(DEFAULT_EXAM, ensure_ascii=False, indent=2), encoding="utf-8")
        if not self.rules_path.exists():
            self.rules_path.write_text(json.dumps(DEFAULT_FORBIDDEN, ensure_ascii=False, indent=2), encoding="utf-8")
        self.cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.rules = json.loads(self.rules_path.read_text(encoding="utf-8"))
        self.rules_version = 1
        self.agents: dict[str, dict] = {}
        self.tl_file = None
        self.dirty = False
        self.radio_targets = {"ble": [], "wifi": []}   # 학생 PC 도우미에게 재 달라고 할 의심 기기 주소 (2초마다 갱신)
        self.radio_keys: set[str] = set()
        self.radio_view: dict[str, dict] = {}           # 의심 기기 주소 → 어느 자리 근처인지
        self.new_session()
        # 신호 탐지기는 자기 잠금을 따로 쓴다. 교착을 피하려고 self.lock 을 쥔 채로 monitor 를 부르지 않는다.
        emit = lambda level, who, text: self.event("신호", level, who, text)  # noqa: E731
        if cloud:                       # 신호 탐지는 교실 노트북(있으면) 또는 학생 PC 도우미들이 하고 결과만 받는다
            self.monitor = CloudMonitor(emit, demo)
        else:
            self.monitor = SIG.Monitor(emit, demo)
            self.monitor.start()

    # -------------------------------------------------- 시험
    def new_session(self):
        with self.lock:
            c = self.cfg
            self.exam = {
                "id": dt.datetime.now().strftime("%Y%m%d_%H%M%S"),
                "title": c.get("title") or "시험", "minutes": int(c.get("minutes") or 30),
                "agentRequired": bool(c.get("agentRequired", True)),
                "fullscreenRequired": bool(c.get("fullscreenRequired", True)),
                "status": "ready", "startAt": None, "endAt": None, "endedAt": None,
            }
            self.load_questions()
            self.students: dict[str, dict] = {}
            self.by_no: dict[str, str] = {}
            self.timeline: list[dict] = []
            self.memos: list[dict] = []
            self.radio_said: dict[tuple, int] = {}       # (기기 종류, 학생) → 위치를 마지막으로 기록한 시각
            for a in self.agents.values():
                a["sid"] = None
            self.dir = self.data / "records" / self.exam["id"]
            self.dir.mkdir(parents=True, exist_ok=True)
            if self.tl_file:
                self.tl_file.close()
            self.tl_file = open(self.dir / "기록.csv", "a", newline="", encoding="utf-8-sig")
            self.tl_csv = csv.writer(self.tl_file)
            self.tl_csv.writerow(["시각", "출처", "중요도", "누구·무엇", "내용"])
            self.event("시스템", "info", "", f"시험 준비: {self.exam['title']}")

    def load_questions(self):
        """시험 설정(self.cfg)의 문항에 번호를 붙여 이번 시험의 문항으로 삼는다."""
        self.questions = [q | {"no": i + 1, "points": int(q.get("points") or 1)}
                          for i, q in enumerate(self.cfg.get("questions") or [])]

    def save_cfg(self):
        """시험 설정을 exam.json 에 저장한다. 쓰다가 끊겨도 파일이 깨지지 않게 임시 파일에 쓴 뒤 바꿔 놓는다."""
        tmp = self.cfg_path.with_name(self.cfg_path.name + ".tmp")
        tmp.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.cfg_path)

    def event(self, src: str, level: str, who: str, text: str, sid: str | None = None) -> dict:
        with self.lock:
            e = {"t": now_ms(), "time": hms(), "src": src, "level": level, "who": who, "text": text}
            if sid:
                e["sid"] = sid
                st = self.students.get(sid)
                if st is not None:
                    st["events"].append(e)
            self.timeline.append(e)
            if len(self.timeline) > TIMELINE_MAX:
                del self.timeline[: len(self.timeline) - TIMELINE_MAX]
            self.tl_csv.writerow([e["time"], src, {"info": "보통", "warn": "주의", "alert": "경고"}[level], who, text])
            self.tl_file.flush()
            self.dirty = True
            return e

    def public_exam(self) -> dict:
        ex = self.exam
        return {k: ex[k] for k in ("id", "title", "minutes", "agentRequired", "fullscreenRequired",
                                   "status", "startAt", "endAt")} | {
            "questionCount": len(self.questions), "serverTime": now_ms(),
            "helperExe": AGENT_EXE.is_file()}             # 도우미 프로그램을 exe 로도 내려 줄 수 있는가

    def tick(self):
        """요청이 올 때마다, 그리고 2초마다 불린다. 시간이 지나야 알 수 있는 일을 처리."""
        with self.lock:
            t, ex = now_ms(), self.exam
            if ex["status"] == "running" and t > ex["endAt"] + 4_000:
                self.end_exam("시간 종료")
            if ex["status"] == "ended" and not ex.get("missingChecked") and t > ex["endedAt"] + 20_000:
                ex["missingChecked"] = True
                for st in self.students.values():
                    if st["stage"] == "exam" and not st["submitted"]:
                        self.event("학생", "warn", st["label"], "제출 기록 없음 — 시험 화면이 닫혀 있었을 수 있음 (저장된 답안까지만 남음)", st["sid"])
            if ex["status"] != "running":
                return
            for st in self.students.values():
                if st["stage"] != "exam" or st["submitted"]:
                    continue
                lv = st["leaving"]
                if lv and not lv["warned"] and t - lv["since"] > LONG_AWAY_MS:
                    lv["warned"] = True
                    self.event("학생", "alert", st["label"], f"{LONG_AWAY_MS // 1000}초 넘게 시험 화면 밖에 있음", st["sid"])
                offline = t - st["lastSeen"] > ONLINE_MS
                if offline and not st["offlineWarned"]:
                    st["offlineWarned"] = True
                    self.event("학생", "alert", st["label"], "시험 화면과 연결이 끊김 (브라우저를 닫았거나 네트워크 문제)", st["sid"])
                elif not offline and st["offlineWarned"]:
                    st["offlineWarned"] = False
                    self.event("학생", "info", st["label"], "시험 화면 다시 연결됨", st["sid"])
                if ex["agentRequired"]:
                    ag = self.agents.get(st["agentId"] or "")
                    lost = not ag or t - ag["lastSeen"] > AGENT_ONLINE_MS
                    if lost and not st["agentLost"]:
                        st["agentLost"] = True
                        st["agentLostCount"] += 1
                        self.event("학생", "alert", st["label"], "도우미 프로그램 연결이 끊김 — 시험 화면을 가림", st["sid"])
                    elif not lost and st["agentLost"]:
                        st["agentLost"] = False
                        self.event("학생", "info", st["label"], "도우미 프로그램 다시 연결됨", st["sid"])

    def end_exam(self, why: str):
        ex = self.exam
        ex["status"], ex["endedAt"] = "ended", now_ms()
        self.event("시스템", "info", "", f"시험 종료 ({why}) — 학생 화면이 자동으로 제출합니다")

    # -------------------------------------------------- 학생
    def join(self, no: str, name: str, seat: str, ip: str) -> dict:
        with self.lock:
            no, name, seat = clip(no, 20).strip(), clip(name, 20).strip(), clip(seat, 10).strip()
            if not no or not name:
                raise Refuse(400, "학번과 이름을 입력하세요.")
            if self.exam["status"] == "ended":
                raise Refuse(400, "시험이 이미 끝났습니다.")
            if no in self.by_no:
                st = self.students[self.by_no[no]]
                if st["name"] != name:
                    raise Refuse(400, "이 학번으로 이미 다른 이름이 입장해 있습니다. 감독관에게 알려 주세요.")
                st["seat"] = seat or st["seat"]
                st["lastSeen"] = now_ms()
                self.event("학생", "info", st["label"], "다시 입장", st["sid"])
                return st
            sid = secrets.token_urlsafe(16)
            st = {"sid": sid, "no": no, "name": name, "seat": seat, "label": f"{no} {name}", "ip": ip,
                  "joinedAt": now_ms(), "lastSeen": now_ms(), "stage": "joined",
                  "visible": True, "focus": True, "fullscreen": False,
                  "away": 0, "awayMs": 0, "leaving": None, "locked": None,
                  "agentId": None, "agentLost": False, "agentLostCount": 0, "offlineWarned": False,
                  "programs": 0, "progSeen": {}, "pasteTries": 0,
                  "bulkInputs": 0, "foregroundSwitches": 0,   # 안 친 답(붙여넣기), 시험 중 다른 창 전환
                  "nearDevice": 0,                            # 의심 기기가 이 자리 근처라고 기록된 횟수 (신호 세기 비교)
                  # 소명 자료: 감독관이 요청하면 학생이 '직접' 제출(거부 가능). 자동으로는 올라오지 않는다.
                  "evidence": {"requested": None, "reason": "", "declined": False, "submitted": {},
                               "screenWanted": None, "screenError": ""},   # 학생이 [소명 자료 제출]을 누름 → 도우미가 화면 기록을 보냄
                  "answers": {}, "answered": 0, "submitted": None, "score": None, "max": None, "events": []}
            self.students[sid] = st
            self.by_no[no] = sid
            self.event("학생", "info", st["label"], "입장" + (f" · 자리 {seat}" if seat else ""), sid)
            return st

    def student(self, sid) -> dict:
        st = self.students.get(clip(sid, 64))
        if not st:
            raise Refuse(404, "입장 정보가 없습니다. 처음 화면에서 다시 입장하세요.", rejoin=True)
        return st

    def agent_of(self, st: dict) -> dict | None:
        return self.agents.get(st["agentId"] or "")

    def block_reason(self, st: dict) -> str | None:
        """시험을 시작(문제를 받기)할 수 없는 이유. 없으면 None."""
        if not self.exam["agentRequired"]:
            return None
        ag = self.agent_of(st)
        if not ag:
            return "도우미 프로그램이 연결되지 않았습니다."
        if now_ms() - ag["lastSeen"] > AGENT_ONLINE_MS:
            return "도우미 프로그램 연결이 끊겼습니다. 프로그램을 다시 실행하세요."
        if not ag["supported"]:
            return "이 컴퓨터에서는 도우미 프로그램이 프로그램 검사를 할 수 없습니다. 감독관에게 알려 주세요."
        if ag["matches"]:
            return f"금지 프로그램 {len(ag['matches'])}개가 실행 중입니다. 모두 끈 뒤 시작하세요."
        return None

    def me(self, st: dict) -> dict:
        ag = self.agent_of(st)
        online = bool(ag and now_ms() - ag["lastSeen"] < AGENT_ONLINE_MS)
        agent = None
        if ag:
            agent = {"online": online, "host": ag["host"], "dryRun": ag["dryRun"], "supported": ag["supported"],
                     "matches": ag["matches"] if online else [], "sameIp": ag["ip"] == st["ip"]}
        return {"sid": st["sid"], "label": st["label"], "no": st["no"], "name": st["name"], "seat": st["seat"],
                "stage": st["stage"], "locked": st["locked"], "away": st["away"], "awaySec": st["awayMs"] // 1000,
                "leaving": bool(st["leaving"]), "submitted": bool(st["submitted"]), "answered": st["answered"],
                "programs": st["programs"], "evidence": ev_public(st["evidence"]),
                "agent": agent, "blockReason": self.block_reason(st)}

    def student_event(self, st: dict, d: dict):
        t = d.get("type")
        st["lastSeen"] = now_ms()
        sid, lab, ex = st["sid"], st["label"], self.exam
        in_exam = st["stage"] == "exam" and not st["submitted"] and ex["status"] == "running"
        if t == "hb":
            st["visible"], st["focus"] = bool(d.get("visible", True)), bool(d.get("focus", True))
            st["fullscreen"] = bool(d.get("fullscreen"))
        elif t == "stage":
            ok = d.get("stage") == "check" or (d.get("stage") == "ready" and self.block_reason(st) is None)
            if ok and st["stage"] in ("joined", "check", "ready"):
                if st["stage"] != d["stage"]:
                    st["stage"] = d["stage"]
                    self.event("학생", "info", lab, "시험 전 점검 시작" if d["stage"] == "check" else "점검 통과 — 시험 시작 대기", sid)
        elif t == "answer" and in_exam:
            st["answers"][clip(d.get("no"), 6)] = clip(d.get("ans"), 5000)
            st["answered"] = sum(1 for v in st["answers"].values() if v.strip())
            self.dirty = True
        elif t == "leave" and in_exam and not st["leaving"]:
            why = clip(d.get("why"), 40) or "화면 이탈"
            st["away"] += 1
            st["leaving"] = {"since": now_ms(), "why": why, "warned": False}
            # 봐주는 횟수 없이, 벗어나는 순간 잠근다. 감독관이 확인하고 풀어 줘야 이어진다.
            if st["locked"]:
                self.event("학생", "alert", lab, f"시험 화면을 벗어남 ({why}) · {st['away']}회째 (이미 잠김)", sid)
            else:
                st["locked"] = f"시험 화면을 벗어났습니다 ({why} · {st['away']}회째)"
                self.event("학생", "alert", lab, f"시험 화면을 벗어남 ({why}) · {st['away']}회째 → 시험 화면 잠금, 감독관 확인 필요", sid)
        elif t == "return" and st["leaving"]:
            ms = now_ms() - st["leaving"]["since"]        # 서버가 잰 시간 (학생 화면이 보낸 값은 믿지 않는다)
            st["awayMs"] += ms
            st["leaving"] = None
            self.event("학생", "info", lab, f"시험 화면으로 돌아옴 · {max(1, round(ms / 1000))}초 동안 벗어나 있었음", sid)
        elif t == "paste" and in_exam:
            st["pasteTries"] += 1
            self.event("학생", "warn", lab, "붙여넣기 시도를 막음", sid)
        elif t == "bulkInput" and in_exam:
            st["bulkInputs"] += 1
            added = max(0, min(100000, int(d.get("added") or 0)))
            self.event("학생", "alert", lab, f"답안이 타이핑 없이 입력됨 (붙여넣기·한 번에, {added}자) — {st['bulkInputs']}번째", sid)
        elif t == "note":
            self.event("학생", "warn", lab, clip(d.get("text"), 200), sid)
        elif t == "submit":
            self.submit(st, d)

    def questions_for(self, st: dict) -> dict:
        ex = self.exam
        if st["submitted"]:
            raise Refuse(403, "이미 제출했습니다.")
        if ex["status"] != "running":
            raise Refuse(403, "아직 시험이 시작되지 않았습니다." if ex["status"] == "ready" else "시험이 끝났습니다.")
        why = self.block_reason(st)
        if why:
            raise Refuse(403, why, check=True)
        if st["stage"] != "exam":
            st["stage"] = "exam"
            self.event("학생", "info", st["label"], "시험 시작 (문제를 받음)", st["sid"])
        qs = [{"no": q["no"], "type": q["type"], "text": q["text"], "choices": q.get("choices") or [],
               "points": q["points"]} for q in self.questions]          # 정답은 보내지 않는다
        return {"questions": qs, "answers": st["answers"], "exam": self.public_exam(), "me": self.me(st)}

    def submit(self, st: dict, d: dict):
        if st["submitted"]:
            return
        if st["stage"] != "exam":
            raise Refuse(400, "시험을 시작하지 않아 제출할 수 없습니다.")
        answers = {clip(k, 6): clip(v, 5000) for k, v in (d.get("answers") or {}).items()}
        if answers:
            st["answers"] = answers
        st["answered"] = sum(1 for v in st["answers"].values() if v.strip())
        st["submitted"] = now_ms()
        st["stage"] = "submitted"
        if st["leaving"]:
            st["awayMs"] += now_ms() - st["leaving"]["since"]
            st["leaving"] = None
        st["score"], st["max"] = self.grade(st["answers"])
        self.event("학생", "info", st["label"],
                   ("자동 제출" if d.get("auto") else "제출") + f" · {st['answered']}/{len(self.questions)}문항 응답", st["sid"])

    def grade(self, answers: dict):
        got = mx = 0
        for q in self.questions:
            ans = str(q.get("answer") or "")
            if not ans:
                continue                                    # 정답이 없는 문항(서술형)은 사람이 채점
            mx += q["points"]
            mine = str(answers.get(str(q["no"]), "")).strip()
            ok = (sorted(mine.split()) == sorted(ans.split())) if q["type"] in ("radio", "checkbox") \
                else mine.replace(" ", "") == ans.replace(" ", "")
            got += q["points"] if ok else 0
        return (got, mx) if mx else (None, None)

    # -------------------------------------------------- 도우미 프로그램
    def enabled_rules(self) -> list[dict]:
        return [{k: r.get(k) or [] if k in ("exe", "product", "window") else r.get(k)
                 for k in ("id", "name", "category", "exe", "product", "window")}
                for r in self.rules if r.get("enabled", True)]

    def agent_report(self, d: dict, ip: str) -> dict:
        aid = clip(d.get("agentId"), 64)
        if len(aid) < 12:
            raise Refuse(400, "agentId 가 필요합니다")
        t = now_ms()
        ag = self.agents.get(aid)
        if ag is None:
            ag = self.agents[aid] = {"id": aid, "firstSeen": t, "sid": None, "commands": [], "matches": []}
        ag.update({"lastSeen": t, "ip": ip, "code": clip(d.get("code"), 6), "host": clip(d.get("host"), 40),
                   "os": clip(d.get("os"), 40), "supported": bool(d.get("supported", True)),
                   "dryRun": bool(d.get("dryRun")), "version": clip(d.get("version"), 12)})
        if d.get("bye"):
            ag["lastSeen"] = 0
            return {"ok": True}
        matches = []
        for m in (d.get("matches") or [])[:40]:
            matches.append({"key": clip(m.get("key"), 40), "name": clip(m.get("name"), 40),
                            "category": clip(m.get("category"), 30),
                            "kind": "window" if m.get("kind") == "window" else "process",
                            "exe": clip(m.get("exe"), 60), "count": int(m.get("count") or 1),
                            "how": clip(m.get("how"), 60), "title": clip(m.get("title"), 90)})
        ag["matches"] = matches
        can = d.get("radioCan")
        if isinstance(can, dict):                       # 이 PC가 블루투스·와이파이 세기를 잴 수 있나 (None = 아직 모름)
            ag["radioCan"] = {k: can[k] if isinstance(can.get(k), bool) else None for k in ("ble", "wifi")}
        if isinstance(d.get("radio"), dict):
            self.take_radio(ag, d["radio"], t)
        st = self.students.get(ag["sid"] or "")
        if st and st["agentId"] != aid:
            st, ag["sid"] = None, None
        in_exam = bool(st and st["stage"] == "exam" and not st["submitted"] and self.exam["status"] == "running")
        if st:
            for k in (d.get("killed") or [])[:20]:
                name, exe = clip(k.get("name"), 40), clip(k.get("exe"), 60)
                if k.get("auto"):
                    st["programs"] += 1
                    st["progSeen"][name] = t
                    self.event("학생", "alert", st["label"],
                               f"금지 프로그램 실행: {name} ({exe}) → " + ("자동 종료" if k.get("ok") else "자동 종료 실패"), st["sid"])
                else:
                    tail = "" if k.get("ok") else " — 연습 모드라 끄지 않음" if k.get("dry") else " 실패"
                    self.event("학생", "info", st["label"], f"점검 중 {name} 종료{tail}", st["sid"])
            if in_exam:
                for m in matches:                           # 끄지 못했거나(연습 모드·창) 아직 켜져 있는 것
                    if t - st["progSeen"].get(m["name"], 0) > 30_000:
                        st["programs"] += 1
                        tail = " (연습 모드라 끄지 않음)" if ag["dryRun"] and m["kind"] == "process" else ""
                        what = f"창 제목 '{m['title']}'" if m["kind"] == "window" else m["exe"]
                        self.event("학생", "alert", st["label"], f"금지 프로그램 실행 중: {m['name']} · {what}{tail}", st["sid"])
                    st["progSeen"][m["name"]] = t
            # 시험 중 다른 창을 앞에 둠 (도우미가 바뀔 때만 보냄 — 창 이름·제목만, 키 입력은 아님)
            fg = d.get("foreground")
            if in_exam and isinstance(fg, dict):
                name = clip(fg.get("name") or fg.get("exe"), 40)
                title = clip(fg.get("title"), 90)
                if "hufs test agent" not in (title or "").lower():     # 시험 창은 세지 않는다 (혹시 들어와도)
                    st["foregroundSwitches"] += 1
                    self.event("학생", "alert", st["label"], f"시험 중 다른 창을 앞에 둠: {name}" + (f" · {title}" if title else ""), st["sid"])
        # 클라우드에서 교실 노트북이 없으면 학생 PC 도우미들이 의심 기기를 찾는다 (입장한 학생의 도우미, 감시가 켜져 있을 때만)
        scan = None
        helpers = self.monitor.helpers if self.cloud and self.monitor.helper_mode() else None
        if helpers and st and not st["submitted"] and helpers.mode != "off":
            scan = {"salt": helpers.salt}
            if isinstance(d.get("scout"), dict):
                hist = ag.setdefault("radioHist", {})
                for x in helpers.take(aid, d["scout"], t):     # 같은 값으로 자리 찾기도 한다
                    q = hist.setdefault(x["k"], [])
                    q.append((t, float(x["v"]) if x["src"] == "ble" else x["v"] / 2 - 100))
                    del q[:-RADIO_KEEP]
                for a in [a for a, q in hist.items() if t - q[-1][0] > RADIO_FRESH_MS * 4]:
                    del hist[a]
        cmds, ag["commands"] = ag["commands"], []
        resp = {"ok": True, "paired": bool(st), "student": st["label"] if st else None,
                "studentNo": st["no"] if st else None, "examId": self.exam["id"],
                "examTitle": self.exam["title"], "examStatus": self.exam["status"],
                "autoKill": in_exam, "commands": cmds, "rulesVersion": self.rules_version,
                "evidenceRequested": bool(st and st["evidence"]["requested"] and not st["evidence"]["declined"]),
                "evidenceUpload": (st["evidence"].get("screenWanted") if st and st["evidence"]["requested"]
                                   and "screen" not in st["evidence"]["submitted"] and not st["evidence"]["declined"]
                                   else None),
                "interval": 2.0 if in_exam else 1.0}
        if scan:
            resp["scan"] = scan                         # 이 값으로 주소를 가려 의심 기기만 보내 달라고 한다
        elif in_exam and (self.radio_targets["ble"] or self.radio_targets["wifi"]):
            resp["radioTargets"] = self.radio_targets   # 이 주소들의 세기만 재 달라고 한다 (시험 중, 의심 기기가 있을 때만)
        if d.get("rulesVersion") != self.rules_version:
            resp["rules"] = self.enabled_rules()
        return resp

    # -------------------------------------------------- 자리 위치 찾기
    def take_radio(self, ag: dict, rd: dict, t: int):
        """도우미가 잰 의심 기기의 신호 세기를 받아 둔다. 재 달라고 한 주소의, 말이 되는 값만 받는다."""
        hist = ag.setdefault("radioHist", {})
        for src, lo, hi in (("ble", -127, 0), ("wifi", 0, 100)):
            vals = rd.get(src)
            if not isinstance(vals, dict):
                continue
            for addr, v in list(vals.items())[:RADIO_MAX]:
                a = str(addr).lower()[:40]
                if a not in self.radio_keys or isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                    continue
                q = hist.setdefault(a, [])
                q.append((t, float(v) if src == "ble" else v / 2 - 100))   # 와이파이 %는 대략의 dBm 으로 (Windows: 0%≈-100, 100%≈-50)
                del q[:-RADIO_KEEP]
        for a in [a for a, q in hist.items() if t - q[-1][0] > RADIO_FRESH_MS * 4]:
            del hist[a]

    def refresh_radio(self, sig: dict):
        """2초마다: 의심 기기마다 학생 PC 들이 잰 세기를 모아 가장 가까운 자리를 찾는다.
        sig 는 APP.lock 밖에서 받아 온 신호 탐지 상태 (monitor 를 이 잠금 안에서 부르지 않는다)."""
        t = now_ms()
        with self.lock:
            live = [s for s in (sig.get("suspects") or []) if isinstance(s, dict) and s.get("live") and s.get("addr")
                    and s.get("src") in ("ble", "wifi") and s.get("state") in ("staying", "passing")][:RADIO_MAX]
            self.radio_targets = {k: [str(s["addr"])[:40] for s in live if s["src"] == k] for k in ("ble", "wifi")}
            self.radio_keys = {str(s["addr"]).lower()[:40] for s in live}
            ears = [(st, ag) for st in self.students.values()
                    if st["stage"] == "exam" and not st["submitted"] and (ag := self.agent_of(st))
                    and t - ag["lastSeen"] < AGENT_ONLINE_MS]
            view = {}
            for s in live:
                w = self.locate(s, ears, t)
                if w:
                    view[str(s["addr"]).lower()[:40]] = w
            self.radio_view = view
            for s in live:                              # 머무는 의심 기기의 자리가 분명해지면 기록 (같은 종류·같은 학생은 5분에 한 번)
                w = view.get(str(s["addr"]).lower()[:40])
                if s["state"] != "staying" or not w or not w.get("sure"):
                    continue
                key = (s.get("kind"), w["sid"])
                if t - self.radio_said.get(key, 0) < RADIO_SAY_MS:
                    continue
                self.radio_said[key] = t
                st = self.students.get(w["sid"])
                if st:
                    st["nearDevice"] = st.get("nearDevice", 0) + 1
                gap = f"다음으로 센 자리보다 {w['margin']}dB 셈" if w["margin"] is not None else "다른 학생 PC 에서는 들리지 않음"
                self.event("신호", "warn", clip(s.get("name") or s.get("kindKo"), 80),
                           f"{'[시연] ' if w['demo'] else ''}{s.get('kindKo', '의심 기기')} — {w['seat'] or '자리 미지정'} 자리 근처"
                           f" ({w['label']}) · 학생 PC {w['heard']}대가 신호를 들음, {gap}. 자리에 가서 확인하세요 (자동 판정 아님)",
                           w["sid"])

    def locate(self, s: dict, ears: list, t: int) -> dict | None:
        """학생 PC 들이 잰 세기(최근 몇 번의 중간값)를 비교해 가장 센 자리. 아무도 못 들었으면 듣는 PC 수만."""
        key, src = str(s["addr"]).lower()[:40], s["src"]
        heard, listening = [], 0
        for st, ag in ears:
            if (ag.get("radioCan") or {}).get(src):
                listening += 1
            vals = [v for tt, v in (ag.get("radioHist") or {}).get(key, ()) if t - tt <= RADIO_FRESH_MS]
            if vals:
                heard.append({"sid": st["sid"], "seat": st["seat"], "label": st["label"], "name": st["name"],
                              "dbm": round(statistics.median(vals))})
        demo = False
        if not heard and self.demo and key.startswith("fa:ke"):   # 시연용 가짜 신호: 진짜 PC 는 못 들으니 세기를 지어낸다
            heard, demo = self.demo_heard(key, ears), True
        listening = max(listening, len(heard))
        if not heard:
            return {"heard": 0, "listening": listening} if listening else None
        heard.sort(key=lambda h: -h["dbm"])
        best, second = heard[0], (heard[1] if len(heard) > 1 else None)
        margin = best["dbm"] - second["dbm"] if second else None
        # 둘 이상이 들었으면 차이가 커야, 한 대만 들었으면 다른 PC 도 들을 수 있었는데 못 들은 때만 '분명'
        sure = margin >= RADIO_SURE_DB if second else listening >= 2
        pick = ("sid", "seat", "label", "name", "dbm")
        return {k: best[k] for k in pick} | {
            "margin": margin, "sure": sure, "heard": len(heard), "listening": listening, "demo": demo,
            "alt": {k: second[k] for k in pick} if second and not sure else None,
            "top": [{k: h[k] for k in ("seat", "name", "dbm")} for h in heard[:4]]}

    def demo_heard(self, key: str, ears: list) -> list[dict]:
        """시연 모드의 가짜 기기(FA:KE)는 진짜 학생 PC 가 들을 수 없으므로, 자리 순서대로 그럴듯한 세기를 만든다.
        글라스·이어폰은 한 자리가 분명히 세고, 핫스팟은 두 자리 차이가 작게 (화면에 두 경우가 모두 보이게)."""
        if not ears:
            return []
        ears = sorted(ears, key=lambda e: (e[0]["seat"] or "~", e[0]["no"]))
        near = {"fa:ke:00:00:00:01": 0, "fa:ke:00:00:00:03": 1, "fa:ke:00:00:00:02": 2}.get(key, 0) % len(ears)
        out = []
        for j, (st, _ag) in enumerate(ears):
            d = abs(j - near)
            dbm = (-58 - 3 * d if d <= 1 else -66 - 3 * d) if key == "fa:ke:00:00:00:02" else -50 - 9 * d
            out.append({"sid": st["sid"], "seat": st["seat"], "label": st["label"], "name": st["name"], "dbm": dbm})
        return out

    def with_where(self, sig: dict) -> dict:
        """화면에 보낼 신호 상태에 '어느 자리 근처'를 붙인다 (원래 dict 는 건드리지 않음)."""
        view = self.radio_view
        return sig | {"suspects": [s | {"where": view[k]} if isinstance(s, dict) and (k := str(s.get("addr", "")).lower()[:40]) in view
                                   else s for s in sig.get("suspects") or []]}

    def pair(self, st: dict, agent_id: str = "", code: str = "", ip: str = "") -> dict:
        """학생 화면 ↔ 도우미 프로그램 짝짓기: 주소(agentId) → 연결 코드 → 같은 PC(IP) 순으로 찾는다."""
        t = now_ms()
        cur = self.agent_of(st)
        if cur and t - cur["lastSeen"] < AGENT_ONLINE_MS and not code:
            return {"paired": True}
        online = [a for a in self.agents.values() if t - a["lastSeen"] < AGENT_ONLINE_MS]
        ag = None
        if agent_id:
            ag = next((a for a in online if a["id"] == agent_id), None)
        if not ag and code:
            code = "".join(ch for ch in code if ch.isdigit())
            ag = next((a for a in online if a["code"] == code), None)
            if not ag:
                return {"paired": False, "reason": "연결 코드가 맞는 도우미 프로그램을 찾지 못했습니다."}
        if not ag and not self.cloud:       # 클라우드에서는 한 교실이 같은 공인 주소로 보여서 '같은 PC'를 주소로 알 수 없다
            def free(a):
                other = self.students.get(a["sid"] or "")
                return other is None or other is st or bool(other["submitted"])
            cands = [a for a in online if a["ip"] == ip and free(a)]
            if len(cands) == 1:
                ag = cands[0]
            elif len(cands) > 1:
                return {"paired": False, "reason": "같은 주소에서 도우미 프로그램이 여러 개 실행 중입니다. 연결 코드를 입력하세요."}
        if not ag:
            return {"paired": False, "reason": "실행 중인 도우미 프로그램을 찾지 못했습니다."
                    + (" 도우미 프로그램이 열어 준 창에서 입장하거나, 프로그램 창에 나온 연결 코드를 입력하세요." if self.cloud else "")}
        prev = self.students.get(ag["sid"] or "")
        if prev and prev is not st:
            prev["agentId"] = None
        ag["sid"], st["agentId"] = st["sid"], ag["id"]
        self.event("학생", "info", st["label"], f"도우미 프로그램 연결됨 (PC 이름 {ag['host'] or '?'})"
                   + (" · 연습 모드" if ag["dryRun"] else ""), st["sid"])
        if ag["ip"] != st["ip"]:
            self.event("학생", "warn", st["label"], "도우미 프로그램이 시험 화면과 다른 컴퓨터(주소)에서 실행 중일 수 있음", st["sid"])
        return {"paired": True}

    def agent_kill(self, st: dict, key: str):
        ag = self.agent_of(st)
        if not ag:
            raise Refuse(400, "도우미 프로그램이 연결되지 않았습니다.")
        if st["stage"] == "exam":
            raise Refuse(400, "시험 중에는 자동으로 종료됩니다.")
        ag["commands"].append({"action": "kill", "key": clip(key, 40) or "*"})

    # -------------------------------------------------- 감독관
    def summary(self, st: dict) -> dict:
        t = now_ms()
        ag = self.agent_of(st)
        a_on = bool(ag and t - ag["lastSeen"] < AGENT_ONLINE_MS)
        online = t - st["lastSeen"] < ONLINE_MS
        if st["submitted"]:
            view = "submitted"
        elif not online:
            view = "offline"
        elif st["locked"]:
            view = "locked"
        elif st["leaving"]:
            view = "away"
        else:
            view = st["stage"]
        in_exam = st["stage"] == "exam" and not st["submitted"]
        matches = ag["matches"] if a_on else []
        attention = bool(not st["submitted"] and (
            st["locked"] or st["leaving"] or st["away"] or st["bulkInputs"] or st["foregroundSwitches"]
            or (in_exam and (not online or matches or (self.exam["agentRequired"] and not a_on)))))
        return {k: st[k] for k in ("sid", "no", "name", "seat", "label", "stage", "locked", "away", "programs",
                                   "answered", "submitted", "score", "max", "agentLostCount", "pasteTries",
                                   "bulkInputs", "foregroundSwitches")} | {
            "view": view, "online": online, "attention": attention,
            "awaySec": (st["awayMs"] + (t - st["leaving"]["since"] if st["leaving"] else 0)) // 1000,
            "leavingSec": (t - st["leaving"]["since"]) // 1000 if st["leaving"] else None,
            "leavingWhy": st["leaving"]["why"] if st["leaving"] else None,
            "agent": {"paired": bool(ag), "online": a_on, "dryRun": bool(ag and ag["dryRun"]),
                      "host": ag["host"] if ag else "", "matches": [m["name"] for m in matches]},
            "evidence": {"requested": bool(st["evidence"]["requested"]), "declined": st["evidence"]["declined"],
                         "submitted": sorted(st["evidence"]["submitted"].keys())}}

    def state(self, via: str = "", proto: str = "") -> dict:
        """via = 감독관이 이 서버를 연 주소(Host). 클라우드에서는 서버가 자기 공인 주소를 모르므로 이것을 학생 접속 주소로 쓴다.
        proto = 앞단(터널·프록시)이 알려 준 X-Forwarded-Proto. https 로 들어왔으면 학생 접속 주소도 https 로."""
        sig = self.monitor.public()                      # self.lock 밖에서
        with self.lock:
            ip = "127.0.0.1" if self.host == "127.0.0.1" else lan_ip()
            via = "".join(c for c in via[:80] if c.isalnum() or c in ".-:[]")
            scheme = "https" if proto.strip().lower() == "https" else "http"
            join = f"{scheme}://{via}/" if self.cloud and via else f"http://{ip}:{self.port}/"
            studs = sorted((self.summary(s) for s in self.students.values()), key=lambda s: (s["seat"] or "~", s["no"]))
            sig = self.with_where(sig)
            near: dict[str, list] = {}                   # 머무는 의심 기기가 근처라고 나온 자리 → 자리 카드에 표시
            for s in sig["suspects"]:
                w = s.get("where") if isinstance(s, dict) else None
                if not w or not w.get("heard") or s.get("state") != "staying" or not s.get("live"):
                    continue
                for x in [w] + ([w["alt"]] if w.get("alt") else []):
                    near.setdefault(x["sid"], []).append({"kindKo": s.get("kindKo", ""), "sure": bool(w["sure"]),
                                                          "demo": bool(w["demo"])})
            for x in studs:
                if x["sid"] in near:
                    x["near"] = near[x["sid"]]
                    x["attention"] = x["attention"] or not x["submitted"]
            return {"exam": self.public_exam(), "students": studs, "signals": sig,
                    "timeline": self.timeline[-300:], "memos": self.memos[-50:],
                    "joinUrl": join, "localOnly": self.host == "127.0.0.1", "cloud": self.cloud,
                    "questionPoints": sum(q["points"] for q in self.questions),
                    "agentsWaiting": sum(1 for a in self.agents.values()
                                         if not a["sid"] and now_ms() - a["lastSeen"] < AGENT_ONLINE_MS),
                    "dataDir": str(self.dir), "version": VERSION}

    def admin_exam(self, d: dict):
        a, ex = d.get("action"), self.exam
        if a == "settings" and ex["status"] == "ready":
            if d.get("title"):
                ex["title"] = clip(d["title"], 60)
            if d.get("minutes"):
                ex["minutes"] = max(1, min(600, int(d["minutes"])))
            for k in ("agentRequired", "fullscreenRequired"):
                if k in d:
                    ex[k] = bool(d[k])
            for k in ("title", "minutes", "agentRequired", "fullscreenRequired"):
                self.cfg[k] = ex[k]
            self.save_cfg()
        elif a == "start" and ex["status"] == "ready":
            if not self.questions:
                raise Refuse(400, "문항이 없습니다. [문항 편집]에서 문항을 먼저 만들어 주세요.")
            ex["status"], ex["startAt"] = "running", now_ms()
            ex["endAt"] = ex["startAt"] + ex["minutes"] * 60_000
            opts = [f"{ex['minutes']}분", "화면 이탈 시 바로 잠금",
                    "도우미 프로그램 필수" if ex["agentRequired"] else "도우미 프로그램 없이",
                    "전체 화면 고정" if ex["fullscreenRequired"] else "전체 화면 고정 안 함"]
            self.event("시스템", "info", "", f"시험 시작: {ex['title']} · " + " · ".join(opts))
        elif a == "extend" and ex["status"] == "running":
            m = max(1, min(60, int(d.get("minutes") or 5)))
            ex["endAt"] += m * 60_000
            self.event("시스템", "info", "", f"시험 시간 {m}분 연장 (종료 {hms(ex['endAt'])})")
        elif a == "end" and ex["status"] == "running":
            self.end_exam("감독관이 끝냄")
        elif a == "new" and ex["status"] != "running":
            self.save(force=True)
            self.new_session()
        else:
            raise Refuse(400, "지금은 할 수 없는 동작입니다.")

    # -------------------------------------------------- 문항 편집 (감독관 화면)
    def admin_questions(self) -> dict:
        """감독관 화면 [문항 편집]에 보여 줄 문항 (정답 포함). 시험을 시작하기 전에만 고칠 수 있다."""
        qs = [{"type": q.get("type"), "points": q["points"], "text": q.get("text") or "",
               "choices": q.get("choices") or [], "answer": q.get("answer") or ""} for q in self.questions]
        return {"questions": qs, "editable": self.exam["status"] == "ready", "status": self.exam["status"]}

    def set_questions(self, raw) -> dict:
        st = self.exam["status"]
        if st == "running":
            raise Refuse(400, "시험이 시작된 뒤에는 문항을 바꿀 수 없습니다.")
        if st != "ready":
            raise Refuse(400, "끝난 시험의 문항은 바꿀 수 없습니다. [새 시험]을 누른 뒤 고쳐 주세요.")
        qs = clean_questions(raw)
        self.cfg["questions"] = qs
        self.save_cfg()
        self.load_questions()
        total = sum(q["points"] for q in qs)
        auto = sum(q["points"] for q in qs if q.get("answer"))
        self.event("감독관", "info", "", f"문항을 바꿈 ({len(qs)}문항 · 총 {total}점, 자동 채점 {auto}점)")
        return {"ok": True, "count": len(qs), "points": total, "autoPoints": auto}

    def admin_student(self, d: dict):
        st = self.student(d.get("sid"))
        a = d.get("action")
        if a == "unlock":
            st["locked"] = None
            self.event("감독관", "info", st["label"], "시험 화면 잠금을 풀어 줌 (다시 벗어나면 또 잠깁니다)", st["sid"])
        elif a == "lock":
            st["locked"] = "감독관이 시험 화면을 잠갔습니다"
            self.event("감독관", "warn", st["label"], "시험 화면을 잠금", st["sid"])
        else:
            raise Refuse(400, "모르는 동작입니다.")

    def set_rules(self, rules):
        out, seen = [], set()
        for r in (rules or [])[:200]:
            rid = clip(r.get("id"), 40) or secrets.token_hex(4)
            if rid in seen:
                continue
            seen.add(rid)
            item = {"id": rid, "name": clip(r.get("name"), 40) or rid, "category": clip(r.get("category"), 30) or "기타",
                    "enabled": bool(r.get("enabled", True))}
            for k in ("exe", "product", "window"):
                item[k] = [clip(x, 60).strip().lower() for x in (r.get(k) or []) if str(x).strip()][:12]
            if item["exe"] or item["product"] or item["window"]:
                out.append(item)
        self.rules = out
        self.rules_version += 1
        self.rules_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        self.event("감독관", "info", "", f"금지 프로그램 목록을 바꿈 (켜진 항목 {sum(1 for r in out if r['enabled'])}개)")

    # -------------------------------------------------- 소명 자료
    # 수험자 PC에만 저장되는 화면 기록·답안 타이핑 이력을, 감독관이 소명을 요청하면
    # '학생이 직접' 골라 제출(거부 가능)하는 흐름. 자동 수집·자동 전송은 없다.
    def evidence_dir(self, st: dict) -> Path:
        return self.dir / "소명자료" / f"{safe_name(st['no'])}_{st['sid'][:6]}"

    def evidence_admin(self, d: dict):
        st = self.student(d.get("sid"))
        ev, a = st["evidence"], d.get("action")
        if a == "request":
            ev["requested"] = now_ms()
            ev["reason"] = clip(d.get("reason"), 200)
            ev["declined"] = False
            self.event("감독관", "warn", st["label"], "소명 자료 요청" + (f" — {ev['reason']}" if ev["reason"] else ""), st["sid"])
        elif a == "cancel":
            ev["requested"] = None
            self.event("감독관", "info", st["label"], "소명 자료 요청 취소", st["sid"])
        else:
            raise Refuse(400, "모르는 동작입니다.")
        self.dirty = True

    def evidence_decline(self, st: dict):
        if not st["evidence"]["requested"]:
            raise Refuse(400, "감독관의 소명 요청이 없습니다.")
        st["evidence"]["declined"] = True
        st["evidence"]["screenWanted"] = None
        self.event("학생", "warn", st["label"], "소명 자료 제출을 거부함 (학생 선택)", st["sid"])
        self.dirty = True

    def evidence_all(self, st: dict):
        """학생이 [소명 자료 제출]을 한 번 누름: 화면 기록은 그 PC 의 도우미 프로그램이 보내게 한다
        (타이핑 이력은 브라우저가 같은 때에 /api/evidence/submit 으로 올린다). 학생이 누르기 전에는 아무것도 보내지 않는다."""
        ev = st["evidence"]
        if not ev["requested"]:
            raise Refuse(400, "감독관의 소명 요청이 없습니다.")
        ev["declined"] = False
        if "screen" not in ev["submitted"]:
            ev["screenWanted"] = now_ms()
            ev["screenError"] = ""
            ag = self.agent_of(st)
            online = bool(ag and now_ms() - ag["lastSeen"] < AGENT_ONLINE_MS)
            self.event("학생", "info", st["label"], "소명 자료 제출을 누름 — 화면 기록은 도우미 프로그램이 보냅니다"
                       + ("" if online else " (지금은 도우미 프로그램이 꺼져 있음)"), st["sid"])
        self.dirty = True

    def agent_evidence(self, aid: str, d: dict, data: bytes | None):
        """도우미 프로그램이 학생 대신 화면 기록 zip 을 올린다. 그 학생이 [소명 자료 제출]을 누른 뒤에만 받는다."""
        ag = self.agents.get(clip(aid, 64))
        st = self.students.get((ag or {}).get("sid") or "")
        if not ag or not st or st["agentId"] != ag["id"]:
            raise Refuse(403, "이 도우미 프로그램과 이어진 학생이 없습니다.")
        ev = st["evidence"]
        want = d.get("want")
        if not ev["requested"] or not ev.get("screenWanted") or want != ev["screenWanted"]:
            raise Refuse(409, "학생이 제출을 누른 요청이 아닙니다.")
        if d.get("error"):
            ev["screenError"] = clip(d.get("error"), 200)
            ev["screenWanted"] = None
            self.event("학생", "warn", st["label"], "화면 기록을 보내지 못함: " + ev["screenError"], st["sid"])
            self.dirty = True
            return {"ok": True}
        self.evidence_submit(st, "screen", clip(d.get("filename"), 120), data or b"",
                             {"via": "도우미 프로그램", "frames": d.get("frames") if isinstance(d.get("frames"), int) else None})
        ev["screenWanted"] = None
        return {"ok": True}

    def evidence_submit(self, st: dict, kind: str, filename: str, data: bytes, meta: dict):
        if kind not in EVIDENCE_LABEL:
            raise Refuse(400, "알 수 없는 자료 종류입니다.")
        if not st["evidence"]["requested"]:
            raise Refuse(400, "감독관의 소명 요청이 없습니다.")
        if not data:
            raise Refuse(400, "빈 파일입니다.")
        if len(data) > EVIDENCE_MAX_BYTES:
            raise Refuse(413, f"파일이 너무 큽니다 (최대 {EVIDENCE_MAX_BYTES // 1_000_000}MB).")
        folder = self.evidence_dir(st)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (f"{kind}.json" if kind == "typing" else f"{kind}.zip")
        path.write_bytes(data)
        st["evidence"]["declined"] = False
        st["evidence"]["submitted"][kind] = {"at": now_ms(), "bytes": len(data),
                                              "filename": filename or path.name, "path": str(path),
                                              "meta": meta if isinstance(meta, dict) else {}}
        folder.joinpath("정보.txt").write_text(
            f"학생: {st['label']}\n시험: {self.exam['title']} ({self.exam['id']})\n"
            + "".join(f"{EVIDENCE_LABEL[k]}: {v['filename']} ({v['bytes']//1024} KB, {hms(v['at'])})\n"
                      for k, v in st["evidence"]["submitted"].items())
            + "\n※ 학생이 소명을 위해 직접 제출한 자료입니다.\n", encoding="utf-8")
        self.event("학생", "info", st["label"], f"소명 자료 제출: {EVIDENCE_LABEL[kind]} ({len(data)//1024} KB)", st["sid"])
        self.dirty = True

    def evidence_file(self, sid, kind) -> tuple:
        st = self.student(sid)
        v = st["evidence"]["submitted"].get(clip(kind, 12))
        if not v:
            raise Refuse(404, "제출된 자료가 없습니다.")
        p = Path(v["path"])
        if not p.exists():
            raise Refuse(404, "파일을 찾을 수 없습니다.")
        return p, v["filename"] or p.name

    def report(self) -> dict:
        """시험 후 감독 보고서에 들어갈 내용 (자동 판정이 아니라 확인할 단서 모음)."""
        sig = self.monitor.public()
        with self.lock:
            sig = self.with_where(sig)
            ex, rows = self.exam, []
            for st in sorted(self.students.values(), key=lambda s: (s["seat"] or "~", s["no"])):
                flags = []
                if st["away"]:
                    flags.append(f"화면 이탈 {st['away']}회 · 합계 {st['awayMs'] // 1000}초 (벗어날 때마다 잠김)")
                if st["programs"]:
                    flags.append(f"금지 프로그램 {st['programs']}건")
                if st["agentLostCount"]:
                    flags.append(f"도우미 프로그램 끊김 {st['agentLostCount']}회")
                if st["bulkInputs"]:
                    flags.append(f"안 친 답(붙여넣기·한 번에) {st['bulkInputs']}건")
                if st["foregroundSwitches"]:
                    flags.append(f"시험 중 다른 창 {st['foregroundSwitches']}회")
                if st["pasteTries"]:
                    flags.append(f"붙여넣기 시도 {st['pasteTries']}회")
                if st.get("nearDevice"):
                    flags.append(f"의심 기기가 이 자리 근처로 나옴 {st['nearDevice']}회 (학생 PC 신호 세기 비교)")
                if st["stage"] == "exam" and not st["submitted"]:
                    flags.append("제출 기록 없음")
                rows.append({"label": st["label"], "seat": st["seat"], "stage": st["stage"],
                             "away": st["away"], "awaySec": st["awayMs"] // 1000, "programs": st["programs"],
                             "agentLost": st["agentLostCount"], "answered": st["answered"],
                             "submitted": st["submitted"], "score": st["score"], "max": st["max"], "flags": flags,
                             "events": [e for e in st["events"] if e["level"] != "info"]})
            took = [r for r in rows if r["stage"] in ("exam", "submitted")]
            sig_events = [e for e in self.timeline if e["src"] == "신호" and e["level"] != "info"]
            return {"exam": ex | {"questionCount": len(self.questions)}, "generatedAt": now_ms(),
                    "totals": {"joined": len(rows), "took": len(took),
                               "submitted": sum(1 for r in rows if r["submitted"]),
                               "leaveStudents": sum(1 for r in rows if r["away"]),
                               "leaveCount": sum(r["away"] for r in rows),
                               "programStudents": sum(1 for r in rows if r["programs"]),
                               "programCount": sum(r["programs"] for r in rows),
                               "agentLostStudents": sum(1 for r in rows if r["agentLost"]),
                               "signalAlerts": len(sig_events), "flagged": sum(1 for r in rows if r["flags"])},
                    "students": rows, "signalEvents": sig_events,
                    "signals": {"baseline": sig["baseline"], "seated": sig["seated"],
                                "suspects": [s for s in sig["suspects"] if s["state"] == "staying"]},
                    "memos": self.memos, "timeline": self.timeline}

    # -------------------------------------------------- 저장
    def save(self, force: bool = False):
        with self.lock:
            if not (self.dirty or force):
                return
            self.dirty = False
            data = {"exam": self.exam, "students": list(self.students.values()), "memos": self.memos,
                    "timeline": self.timeline}
            path = self.dir
        tmp = path / "상태.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(path / "상태.json")


# ====================================================================== HTTP
class Handler(SimpleHTTPRequestHandler):
    server_version = "HufsTestAgent/" + VERSION
    protocol_version = "HTTP/1.1"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, fmt, *args):
        pass                                            # 실행 창을 조용하게

    def ip(self) -> str:
        return self.client_address[0].replace("::ffff:", "")

    def is_proctor(self) -> bool:
        key = self.headers.get("X-Proctor-Key")
        if not key:                                  # 파일 내려받기 링크는 헤더를 못 붙이므로 ?key= 도 허용
            key = parse_qs(urlparse(self.path).query).get("key", [""])[0]
        ok = secrets.compare_digest((key or "").encode("utf-8", "replace"), APP.code.encode())
        if APP.cloud:                                # 클라우드에서는 '이 컴퓨터에서 열었으니 감독관'이라고 보지 않는다
            return ok
        return self.ip() in ("127.0.0.1", "::1") or ok

    def send_json(self, obj, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        if n > 2_000_000:
            self.close_connection = True              # 읽지 않은 본문이 남으므로 연결을 닫는다
            return {}
        try:
            d = json.loads(self.rfile.read(n))
            return d if isinstance(d, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def guard(self, fn):
        try:
            APP.tick()
            out = fn()
            self.send_json(out if out is not None else {"ok": True})
        except Refuse as r:
            self.send_json({"error": r.msg, **r.extra}, r.code)
        except (KeyError, TypeError, ValueError) as e:
            self.send_json({"error": f"요청을 처리하지 못했습니다 ({type(e).__name__})"}, 400)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[{hms()}] {self.path} 처리 중 오류: {type(e).__name__}: {e}\n")
            self.send_json({"error": "서버 오류가 났습니다."}, 500)

    # ------------------------------------------ GET
    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        if p in ("/download/agent", "/download/agent.exe", "/download/agent.py"):
            # /download/agent = exe 가 있으면 exe, 없으면 .py   ·   .exe / .py 를 붙이면 그 형식만
            if p != "/download/agent.py" and AGENT_EXE.is_file():
                path, ctype = AGENT_EXE, "application/octet-stream"
                name = agent_exe_name(self.headers.get("Host") or "", self.headers.get("X-Forwarded-Proto") or "")
            elif p == "/download/agent.exe":
                return self.send_json({"error": "exe 파일이 아직 없습니다. 감독 서버 PC에서 build_agent_exe.bat 으로 만들어 주세요."}, 404)
            else:
                path, ctype, name = AGENT_PY, "text/x-python; charset=utf-8", "hufs_test_agent.py"
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(size))
                self.end_headers()
                shutil.copyfileobj(f, self.wfile)
            return
        if not p.startswith("/api/"):
            return super().do_GET()
        if p == "/api/exam":
            return self.guard(lambda: APP.public_exam())
        if p == "/api/me":
            def f():
                with APP.lock:
                    st = APP.student(q.get("sid"))
                    st["lastSeen"] = now_ms()
                    return {"me": APP.me(st), "exam": APP.public_exam()}
            return self.guard(f)
        if p == "/api/questions":
            def f():
                with APP.lock:
                    return APP.questions_for(APP.student(q.get("sid")))
            return self.guard(f)
        if not self.is_proctor():
            return self.send_json({"error": "감독관 코드가 필요합니다.", "needKey": True}, 403)
        if p == "/api/admin/state":
            return self.guard(lambda: APP.state(self.headers.get("Host") or "", self.headers.get("X-Forwarded-Proto") or ""))
        if p == "/api/admin/student":
            def f():
                with APP.lock:
                    st = APP.student(q.get("sid"))
                    qs = [{"no": x["no"], "type": x["type"], "text": x["text"], "answer": x.get("answer", ""),
                           "points": x["points"]} for x in APP.questions]
                    return APP.summary(st) | {"answers": st["answers"], "events": st["events"][-200:], "questions": qs}
            return self.guard(f)
        if p == "/api/admin/forbidden":
            return self.guard(lambda: {"rules": APP.rules})
        if p == "/api/admin/questions":
            def f():
                with APP.lock:
                    return APP.admin_questions()
            return self.guard(f)
        if p == "/api/admin/report":
            return self.guard(APP.report)
        if p == "/api/admin/export.csv":
            with APP.lock:
                APP.tl_file.flush()
                body = (APP.dir / "기록.csv").read_bytes()
                name = f"record_{APP.exam['id']}.csv"
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if p == "/api/admin/evidence":              # 학생이 제출한 소명 자료 내려받기
            try:
                with APP.lock:
                    path, fname = APP.evidence_file(q.get("sid"), q.get("kind"))
                    body = path.read_bytes()
            except Refuse as r:
                return self.send_json({"error": r.msg}, r.code)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip" if path.suffix == ".zip" else "application/json; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(fname))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_json({"error": "없는 주소입니다."}, 404)

    def evidence_submit_route(self):
        """학생이 소명 자료(파일)를 직접 올리는 경로. 본문이 클 수 있어 따로 읽는다."""
        try:
            APP.tick()
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > int(EVIDENCE_MAX_BYTES * 1.4) + 4096:
                self.close_connection = True
                return self.send_json({"error": "업로드 크기가 올바르지 않습니다."}, 413)
            d = json.loads(self.rfile.read(n))
            try:
                data = base64.b64decode((d.get("dataB64") or "").encode("ascii"))
            except (ValueError, UnicodeEncodeError):
                return self.send_json({"error": "파일을 읽지 못했습니다."}, 400)
            with APP.lock:
                st = APP.student(d.get("sid"))
                APP.evidence_submit(st, clip(d.get("kind"), 12), clip(d.get("filename"), 120), data, d.get("meta"))
                return self.send_json({"ok": True, "me": APP.me(st)})
        except Refuse as r:
            self.send_json({"error": r.msg, **r.extra}, r.code)
        except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError):
            self.send_json({"error": "요청을 처리하지 못했습니다."}, 400)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[{hms()}] 소명 자료 업로드 오류: {type(e).__name__}: {e}\n")
            self.send_json({"error": "서버 오류가 났습니다."}, 500)

    def agent_evidence_route(self):
        """도우미 프로그램이 화면 기록 zip 을 올리는 경로 (학생이 [소명 자료 제출]을 누른 뒤에만). 본문이 클 수 있어 따로 읽는다."""
        try:
            APP.tick()
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > int(EVIDENCE_MAX_BYTES * 1.4) + 4096:
                self.close_connection = True
                return self.send_json({"error": "업로드 크기가 올바르지 않습니다."}, 413)
            d = json.loads(self.rfile.read(n))
            data = None
            if not d.get("error"):
                try:
                    data = base64.b64decode((d.get("dataB64") or "").encode("ascii"))
                except (ValueError, UnicodeEncodeError):
                    return self.send_json({"error": "파일을 읽지 못했습니다."}, 400)
            with APP.lock:
                return self.send_json(APP.agent_evidence(str(d.get("agentId") or ""), d, data))
        except Refuse as r:
            self.send_json({"error": r.msg, **r.extra}, r.code)
        except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError):
            self.send_json({"error": "요청을 처리하지 못했습니다."}, 400)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[{hms()}] 도우미 소명 자료 업로드 오류: {type(e).__name__}: {e}\n")
            self.send_json({"error": "서버 오류가 났습니다."}, 500)

    # ------------------------------------------ POST
    def do_POST(self):
        p = urlparse(self.path).path
        if p == "/api/evidence/submit":
            return self.evidence_submit_route()
        if p == "/api/agent/evidence":
            return self.agent_evidence_route()
        d = self.read_json()
        ip = self.ip()

        def locked(fn):
            def run():
                with APP.lock:
                    return fn()
            return self.guard(run)

        if p == "/api/join":
            def f():
                st = APP.join(d.get("no", ""), d.get("name", ""), d.get("seat", ""), ip)
                return {"sid": st["sid"], "label": st["label"], "submitted": bool(st["submitted"]), "exam": APP.public_exam()}
            return locked(f)
        if p == "/api/event":
            def f():
                st = APP.student(d.get("sid"))
                APP.student_event(st, d)
                return {"ok": True, "exam": APP.public_exam(), "me": APP.me(st)}
            return locked(f)
        if p == "/api/agent/report":
            return locked(lambda: APP.agent_report(d, ip))
        if p == "/api/agent/pair":
            def f():
                st = APP.student(d.get("sid"))
                st["lastSeen"] = now_ms()
                res = APP.pair(st, clip(d.get("agentId"), 64), clip(d.get("code"), 12), ip)
                return res | {"me": APP.me(st), "exam": APP.public_exam()}
            return locked(f)
        if p == "/api/agent/kill":
            def f():
                APP.agent_kill(APP.student(d.get("sid")), d.get("key", "*"))
            return locked(f)
        if p == "/api/evidence/all":                # 학생이 [소명 자료 제출]을 한 번 누름 → 화면 기록은 도우미가 보냄
            def f():
                st = APP.student(d.get("sid"))
                APP.evidence_all(st)
                return {"ok": True, "me": APP.me(st)}
            return locked(f)
        if p == "/api/evidence/decline":            # 학생이 소명 자료 제출을 거부
            return locked(lambda: APP.evidence_decline(APP.student(d.get("sid"))))
        if not self.is_proctor():
            return self.send_json({"error": "감독관 코드가 필요합니다.", "needKey": True}, 403)
        if p == "/api/admin/exam":
            started = []

            def f():
                before = APP.exam["status"]
                APP.admin_exam(d)
                if before == "ready" and APP.exam["status"] == "running":
                    started.append(True)
            locked(f)
            if started:                              # 시험 시작 시점의 신호를 '착석 기준선'으로 (APP.lock 밖에서 부른다)
                APP.monitor.command("seated", 60)
            return
        if p == "/api/admin/student":
            return locked(lambda: APP.admin_student(d))
        if p == "/api/admin/evidence":              # 감독관: 소명 자료 요청/취소
            return locked(lambda: APP.evidence_admin(d))
        if p == "/api/admin/forbidden":
            return locked(lambda: APP.set_rules(d.get("rules")))
        if p == "/api/admin/questions":             # 감독관: 문항 만들기·고치기 (시험 시작 전에만)
            return locked(lambda: APP.set_questions(d.get("questions")))
        if p == "/api/admin/scanner":            # 신호 탐지기는 자기 잠금을 쓰므로 APP.lock 없이 부른다
            def f():
                if APP.monitor.command(clip(d.get("action"), 12), float(d.get("seconds") or 60), clip(d.get("addr"), 40)) is False:
                    raise Refuse(409, "교실 노트북의 신호 탐지 프로그램이 연결되지 않았습니다.")
            return self.guard(f)
        if p == "/api/station/sync":             # 교실 노트북의 신호 탐지 프로그램 (감독관 코드로 확인됨)
            if not APP.cloud:
                return self.send_json({"error": "클라우드 모드(--cloud)로 실행한 감독 서버가 아닙니다."}, 400)
            return self.guard(lambda: APP.monitor.sync(d))
        if p == "/api/admin/memo":
            def f():
                text = clip(d.get("text"), 500).strip()
                if text:
                    m = {"t": now_ms(), "time": hms(), "seat": clip(d.get("seat"), 10), "text": text}
                    APP.memos.append(m)
                    APP.event("감독관", "info", f"자리 {m['seat']}" if m["seat"] else "", "메모: " + text)
            return locked(f)
        self.send_json({"error": "없는 주소입니다."}, 404)


def background():
    while True:
        time.sleep(2)
        try:
            APP.tick()
            APP.save()
            # 신호 상태를 받아(APP.lock 밖에서) 의심 기기의 자리 위치를 갱신한다.
            # 클라우드에서는 이것이 감독관 화면이 닫혀 있어도 '교실 노트북 연결 끊김'을 기록하는 역할도 한다.
            APP.refresh_radio(APP.monitor.public())
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[{hms()}] 백그라운드 작업 오류: {e}\n")


def keep_awake(url: str, every: float):
    """무료 클라우드 서버가 잠들지 않게 자기 공개 주소를 주기적으로 연다.
    Render 무료 서버는 15분 동안 '바깥에서 들어오는' 요청이 없으면 잠들고, 잠들었다 깨면 메모리에 있던
    시험 상태가 사라진다. 공개 주소로 보낸 요청은 Render 앞단을 거쳐 다시 들어오므로 들어오는 요청으로 친다.
    (서버가 이미 잠들어 있으면 이 스레드도 멈춰 있으므로, 깨어 있는 동안 계속 깨어 있게 하는 역할만 한다)"""
    target = url.rstrip("/") + "/api/exam"
    ok_before = None
    while True:
        time.sleep(every)
        try:
            req = urllib.request.Request(target, headers={"User-Agent": "HufsTestAgent-keep-awake"})
            with urllib.request.urlopen(req, timeout=60) as r:
                r.read()
            if ok_before is not True:                   # 처음 성공할 때와 실패 뒤 다시 될 때만 기록
                print(f"[{hms()}] 깨워 두기: {target} 응답 {r.status} ({every:g}초마다)", flush=True)
            ok_before = True
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[{hms()}] 깨워 두기 요청 실패: {e}\n")
            sys.stderr.flush()
            ok_before = False


APP: App


class Server(ThreadingHTTPServer):
    """교실 PC 수십 대(학생 시험 화면·도우미·감독관 화면)가 한꺼번에 접속해도 받아 주도록 접속 대기열을 늘린 서버.
    파이썬 기본값(5)이면 대기열이 넘칠 때 윈도우가 새 접속을 거절해서(ERR_CONNECTION_REFUSED),
    화면에 필요한 파일(예: common.js) 하나가 빠진 채 열릴 수 있다."""
    request_queue_size = 128
    daemon_threads = True


def main():
    global APP
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = 학생 PC 접속 허용 / 127.0.0.1 = 이 컴퓨터만")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--data", default=str(BASE / "data"), help="시험 설정과 기록을 두는 폴더")
    ap.add_argument("--demo", action="store_true", help="감독관 화면에 '시연용 가짜 신호' 버튼 표시")
    ap.add_argument("--proctor-code", default="", help="다른 컴퓨터에서 감독관 화면을 열 때 쓰는 코드 (기본: 무작위 6자리)")
    ap.add_argument("--cloud", action="store_true",
                    help="클라우드 서버에 올릴 때: 감독관 코드 필수(12자 이상), 신호 탐지는 교실 노트북의 station.py 가 중계")
    ap.add_argument("--keep-awake", default="", metavar="URL",
                    help="무료 클라우드 서버가 잠들지 않게 이 공개 주소를 주기적으로 연다 (Render: --keep-awake=$RENDER_EXTERNAL_URL)")
    ap.add_argument("--keep-awake-every", type=float, default=300.0, metavar="초", help="--keep-awake 간격 (기본 300초)")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    made = False
    if args.cloud:                      # 인터넷에 열리므로 6자리 숫자로는 부족하다
        code = args.proctor_code or os.environ.get("HUFS_PROCTOR_KEY", "")
        made = not code
        code = code or secrets.token_urlsafe(12)
        if len(code) < 12:
            sys.exit("클라우드 모드에서는 감독관 코드가 12자 이상이어야 합니다 (--proctor-code 또는 환경 변수 HUFS_PROCTOR_KEY).")
    else:
        code = args.proctor_code or f"{secrets.randbelow(900000) + 100000}"
    APP = App(Path(args.data), args.demo, args.host, args.port, code, args.cloud)
    threading.Thread(target=background, daemon=True).start()
    wake = args.keep_awake.strip()
    if wake.startswith(("http://", "https://")):
        threading.Thread(target=keep_awake, args=(wake, max(10.0, args.keep_awake_every)), daemon=True).start()
    srv = Server((args.host, args.port), Handler)
    ip = "127.0.0.1" if args.host == "127.0.0.1" else lan_ip()
    print("=" * 64)
    if args.cloud:
        at = f"http://<이 서버의 공인 주소>:{args.port}"
        print(" HUFS Test Agent - 감독 서버 (클라우드 모드)")
        print(f"   감독관 화면   {at}/proctor.html   (감독관 코드 필요)")
        print(f"   학생 접속     {at}/")
        print(f"   도우미 실행   python hufs_test_agent.py --server {at}")
        if AGENT_EXE.is_file():
            print("                 (또는 학생 접속 주소에서 [프로그램 내려받기] → 받은 exe 실행)")
        print(f"   신호 탐지     교실 노트북에서: python server/station.py --server {at}")
        print("   감독관 코드   " + (f"{code}   (이번 실행에서 새로 만든 코드)" if made else "미리 정해 둔 코드를 씁니다 (여기에는 표시하지 않음)"))
    else:
        print(" HUFS Test Agent - 감독 서버")
        print(f"   감독관 화면   http://localhost:{args.port}/proctor.html")
        print(f"   학생 접속     http://{ip}:{args.port}/")
        print(f"   도우미 실행   python hufs_test_agent.py --server http://{ip}:{args.port}")
        if AGENT_EXE.is_file():
            print("                 (또는 학생 접속 주소에서 [프로그램 내려받기] → 받은 exe 실행)")
        print(f"   감독관 코드   {code}   (다른 컴퓨터에서 감독관 화면을 열 때만 필요)")
    if wake.startswith(("http://", "https://")):
        print(f"   깨워 두기     {wake} 를 {max(10.0, args.keep_awake_every):g}초마다 엶 (무료 서버가 잠들지 않게)")
    print(f"   기록 폴더     {APP.dir}")
    print("   끝내려면 Ctrl+C")
    print("=" * 64, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        APP.save(force=True)


if __name__ == "__main__":
    main()
