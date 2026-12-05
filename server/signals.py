"""시험장 신호 탐지 — 감독관 노트북이 주변 블루투스·와이파이 신호를 듣는다.

무엇을 찾나
  블루투스: 기기가 스스로 내보내는 광고 신호 속 '제조사 번호'와 이름
            → AI 글라스(Meta, Ray-Ban·Oakley Meta, Snap Spectacles 등) 의심 기기
            광고 신호의 '종류' → 켜져 있는 무선 이어폰
              Apple 근접 페어링(AirPods·Beats), Fast Pair(그 밖의 이어폰·헤드폰·워치), 이어폰류 이름
              (연결된 뒤 광고를 멈추는 이어폰, 위 셋에 해당하지 않는 이어폰은 못 잡는다)
  와이파이: 주변 와이파이 이름과 주소 → 시험 중 새로 켜진 휴대폰 핫스팟

어떻게 거르나
  1) 기준선: 학생이 들어오기 전 빈 교실의 신호를 '원래 있던 것'으로 기록한다.
  2) 착석 기준선: 학생이 모두 앉은 시험 시작 시점의 신호를 한 번 더 기록한다.
     그 뒤에 처음 나타난 신호는 '시험 중 새로 켜짐'으로 따로 알린다.
       와이파이  — 주소가 그때까지 한 번도 안 보인 것 (핫스팟은 켜 둔 동안 주소가 그대로라 정확하다)
       블루투스  — 주소가 수시로 바뀌므로 주소 대신 '판별 이유'가 그때 없던 것, 그리고 휴대폰류 개수의 증가
  3) 머무는 시간: 복도를 지나가는 사람의 기기는 몇 초만 잡히고 사라진다.
     여러 번 연속으로 잡힐 때만(= 그 자리에 머물 때만) 알린다.
  4) 신호 세기: 가까울수록 빨리 알리고, 아주 약한 신호(옆 교실·벽 너머)는 오래 머물 때만 '주의'로 알린다.

와이파이 목록은 Windows가 마지막으로 검색해 둔 것이라, 주기적으로 '새로 검색'을 요청해 갱신한다.

통신 내용은 보지 않는다. 전파를 막지도 않는다. 결과는 감독관이 확인할 단서일 뿐이다.
"""
from __future__ import annotations

import asyncio
import platform
import re
import subprocess
import threading
import time
from collections import Counter, deque

# ------------------------------------------------------------------ 판별 규칙
GLASSES_COMPANY = {
    0x01AB: "Meta Platforms",
    0x058E: "Meta Platforms Technologies",
    0x0D53: "Luxottica (Ray-Ban·Oakley Meta)",
    0x03C2: "Snap (Spectacles)",
}
GLASSES_NAME = re.compile(r"ray-?ban|rayban|\bmeta\b|oakley|spectacles|rokid|xreal|nreal|even\s*g\d|halliday|"
                          r"brilliant|smart\s*glass|ai\s*glass|안경|글라스", re.I)
EARBUD_NAME = re.compile(r"air\s?pods|\bbuds|buds\d|ear\s?buds?|ear\s?phones?|head\s?phones?|headset|freebuds|linkbuds|"
                         r"wf-\d{3,4}|wh-\d{3,4}|\bbeats\b|powerbeats|에어팟|버즈|이어폰|이어버드", re.I)
APPLE = 0x004C
APPLE_PROXIMITY_PAIRING = 0x07          # Apple 광고의 첫 바이트(종류). AirPods·Beats 가 내보낸다
FAST_PAIR_UUID = "0000fe2c-0000-1000-8000-00805f9b34fb"
QUICK_SHARE = bytes.fromhex("fc128e")   # 같은 UUID를 쓰지만 휴대폰의 '퀵 셰어' 검색 신호 — 이어폰이 아니다
PHONE_COMPANY = {0x004C: "Apple", 0x0075: "Samsung", 0x00E0: "Google", 0x038F: "Xiaomi"}
HOTSPOT_NAME = re.compile(r"iphone|ipad|galaxy|androidap|android|hotspot|핫스팟|pixel|redmi|xiaomi|"
                          r"\bnote\s?\d|\bs2\d|direct-", re.I)
INFRA_NAME = re.compile(r"^(kt_|sk_|u\+|olleh|iptime|giga|seoul|public\s*wifi|free_?wifi|eduroam|hufs|"
                        r"lg_|samsung_?tv|\[lg|direct-..-(lg|hp|epson|canon)|dlink|tp-?link|asus|netgear)", re.I)

KIND_KO = {"glasses": "AI 글라스 의심", "earbuds": "무선 이어폰 의심",
           "hotspot": "휴대폰 핫스팟 의심", "hotspot?": "핫스팟일 수 있음"}
BLE_RANK = {"glasses": 3, "earbuds": 2, "phone": 1, "other": 0}

# 한 번 훑는 주기(초)와 알림까지 필요한 '연속으로 잡힌 횟수'
INTERVAL = 10.0
BLE_SECONDS = 6.0
NEED_ROUNDS = {2: 2, 1: 3, 0: 6}      # 세기 2(가까움)·1(중간)·0(약함) → 필요한 횟수
GAP_RESET_MS = 45_000                  # 이만큼 안 보이면 '머문 횟수'를 처음부터 다시 센다
LIVE_MS = 40_000                       # 이 안에 잡혔으면 '지금 잡힘'
WIFI_RESCAN_ROUNDS = 3                 # 감시 중에는 3번에 한 번(약 30초마다) 와이파이 새로 검색을 요청한다.
#                                        기준선을 재는 동안은 매번. 검색 중에는 무선랜이 잠깐씩 다른 채널을 듣느라
#                                        이 노트북의 통신이 순간 느려질 수 있어서, 시험 중에는 매번 하지 않는다.
WIFI_SCAN_WAIT = 4.0                   # 요청 후 목록이 다 채워질 때까지(초). 실측 약 3초 — 그 전에 읽으면 덜 채워진 목록이 나온다
PHONE_RISE = 2                         # 휴대폰류 블루투스가 착석 때보다 이만큼 늘어난 채로
PHONE_RISE_PRE = 4                     # (시험 전에는 빈 교실 기준선보다 이만큼 — 옆 교실 신호가 출렁여서 더 크게 잡는다)
PHONE_ROUNDS = 3                       # 이 횟수만큼 연속으로 잡히면 알린다 (한 번 튄 것은 알리지 않는다)


def now_ms() -> int:
    return int(time.time() * 1000)


def ble_strength(rssi) -> int:
    if rssi is None:
        return 0
    return 2 if rssi >= -60 else 1 if rssi >= -78 else 0


def wifi_strength(sig) -> int:
    if sig is None:
        return 0
    return 2 if sig >= 80 else 1 if sig >= 50 else 0


BAND = {2: "가까움 · 약 2m 안", 1: "중간 · 약 2~6m", 0: "약함 · 6m 밖이거나 벽 너머"}


def ble_suspect(b: dict) -> bool:
    """하나하나 따라가며 알릴 블루투스 신호인가 (휴대폰류는 개수만 센다).

    약한 이어폰 신호는 아예 보지 않는다. 건물 어디에나 있어서, 넣으면 '착석 때 있던 개수'를 벽 너머 이어폰이
    차지해 교실 안에서 새로 켜진 이어폰을 가리고, 목록도 지나가는 사람들의 이어폰으로 가득 찬다.
    """
    return b["kind"] == "glasses" or (b["kind"] == "earbuds" and ble_strength(b["rssi"]) >= 1)


def classify_ble(name, ids, service=None):
    """ids = 제조사 번호 목록 또는 {제조사 번호: 데이터}, service = {서비스 UUID: 데이터}."""
    mfr = ids if isinstance(ids, dict) else dict.fromkeys(ids, b"")
    for cid in mfr:
        if cid in GLASSES_COMPANY:
            return "glasses", f"블루투스 제조사 번호 0x{cid:04X} {GLASSES_COMPANY[cid]}"
    if name and GLASSES_NAME.search(name):
        return "glasses", f"기기 이름 '{name}'"
    apple = bytes(mfr.get(APPLE) or b"")
    if len(apple) >= 2 and apple[0] == APPLE_PROXIMITY_PAIRING:
        return "earbuds", "Apple 근접 페어링 신호 (AirPods·Beats 계열 이어폰)"
    fast_pair = {str(k).lower(): v for k, v in (service or {}).items()}.get(FAST_PAIR_UUID)
    if fast_pair is not None and not bytes(fast_pair).startswith(QUICK_SHARE):
        return "earbuds", "Fast Pair 신호 (이어폰·헤드폰·워치 등 블루투스 액세서리)"
    if name and EARBUD_NAME.search(name):
        return "earbuds", f"기기 이름 '{name}'"
    for cid in mfr:
        if cid in PHONE_COMPANY:
            return "phone", f"제조사 {PHONE_COMPANY[cid]}"
    return "other", ""


def is_random_mac(bssid: str) -> bool:
    """주소 첫 바이트의 둘째 비트가 1이면 '임의 주소' — 휴대폰 핫스팟에 흔하다."""
    try:
        return (int(bssid.split(":")[0], 16) & 0x02) != 0
    except ValueError:
        return False


def classify_wifi(ssid: str, bssid: str):
    if ssid and HOTSPOT_NAME.search(ssid):
        return "hotspot", f"와이파이 이름 '{ssid}'"
    if ssid and INFRA_NAME.search(ssid):
        return "wifi", ""                       # 공유기·공공 와이파이·가전은 임의 주소를 써도 뺀다
    if is_random_mac(bssid):
        return "hotspot?", "임의 주소(휴대폰 핫스팟에 흔함)"
    return "wifi", ""


# ------------------------------------------------------------------ 와이파이
def parse_netsh(text: str) -> list[dict]:
    """netsh 출력은 Windows 언어마다 달라서 'SSID n :', 'BSSID n :', 'nn%' 모양만 본다."""
    nets, ssid, cur = [], None, None
    for line in text.splitlines():
        m = re.match(r"\s*SSID\s+\d+\s*:\s*(.*)$", line)
        if m:
            ssid = m.group(1).strip()
            continue
        m = re.match(r"\s*BSSID\s+\d+\s*:\s*([0-9a-fA-F:]{17})", line)
        if m:
            cur = {"ssid": ssid or "", "bssid": m.group(1).lower(), "signal": None}
            nets.append(cur)
            continue
        m = re.search(r":\s*(\d{1,3})\s*%", line)
        if m and cur is not None and cur["signal"] is None:
            cur["signal"] = int(m.group(1))
    return nets


def scan_wifi():
    """(목록, 오류 메시지)"""
    sysname = platform.system()
    try:
        if sysname == "Windows":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            raw = subprocess.run(["netsh", "wlan", "show", "networks", "mode=bssid"],
                                 capture_output=True, timeout=20, creationflags=flags).stdout
            text = ""
            for enc in ("utf-8", "cp949", "mbcs"):
                try:
                    text = raw.decode(enc)
                    break
                except (UnicodeDecodeError, LookupError):
                    continue
            err = ""
            if re.search(r"location|위치", text, re.I) and "BSSID" not in text:
                err = "Windows 위치 서비스가 꺼져 있어 와이파이 목록을 못 읽습니다 (설정 > 개인 정보 > 위치 켜기)"
            elif "SSID" not in text:
                err = "와이파이 목록이 비었습니다 (무선랜이 꺼져 있거나 어댑터가 없음)"
            return parse_netsh(text), err
        if sysname == "Linux":
            out = subprocess.run(["nmcli", "-t", "-f", "SSID,BSSID,SIGNAL", "dev", "wifi", "list", "--rescan", "yes"],
                                 capture_output=True, text=True, timeout=30).stdout
            nets = []
            for line in out.splitlines():
                parts = re.split(r"(?<!\\):", line)
                if len(parts) >= 8:
                    nets.append({"ssid": parts[0], "bssid": ":".join(parts[1:7]).replace("\\", "").lower(),
                                 "signal": int(parts[7] or 0)})
            return nets, ""
        return [], f"{sysname}에서는 와이파이 탐지를 지원하지 않습니다"
    except FileNotFoundError:
        return [], "와이파이 목록을 읽는 도구가 없습니다"
    except subprocess.TimeoutExpired:
        return [], "와이파이 목록 읽기 시간 초과"


def request_wifi_scan() -> str:
    """Windows에 '지금 와이파이를 다시 검색하라'고 요청한다. 돌려주는 값은 오류 메시지 ('' = 요청됨).

    netsh 가 보여 주는 목록은 Windows가 마지막으로 검색해 둔 것이다. 요청하지 않으면 방금 켜진 핫스팟이
    한참 뒤에야 보이고, 원래 있던 이웃 공유기가 시험 중에 처음 나타난 것처럼 보이기도 한다.
    요청은 바로 돌아오고, 검색 자체는 몇 초 안에 끝난다 (WIFI_SCAN_WAIT).
    """
    if platform.system() != "Windows":
        return ""                                   # Linux 는 nmcli --rescan yes 가 같은 일을 한다
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class InterfaceInfo(ctypes.Structure):          # WLAN_INTERFACE_INFO
        _fields_ = [("guid", GUID), ("description", ctypes.c_wchar * 256), ("state", ctypes.c_uint)]

    class InterfaceList(ctypes.Structure):          # WLAN_INTERFACE_INFO_LIST (items 는 count 개가 이어진다)
        _fields_ = [("count", wintypes.DWORD), ("index", wintypes.DWORD), ("items", InterfaceInfo * 1)]

    fail = "와이파이 새로 검색을 요청하지 못했습니다 ({}) — Windows가 마지막으로 검색해 둔 목록을 씁니다. " \
           "방금 켜진 핫스팟이 늦게 보일 수 있습니다"
    try:
        wlan = ctypes.WinDLL("wlanapi.dll")
    except OSError:
        return fail.format("무선랜 기능이 없음")
    wlan.WlanOpenHandle.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                    ctypes.POINTER(wintypes.HANDLE)]
    wlan.WlanEnumInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.POINTER(InterfaceList))]
    wlan.WlanScan.argtypes = [wintypes.HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    wlan.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    wlan.WlanFreeMemory.restype = None
    wlan.WlanCloseHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]

    handle, version = wintypes.HANDLE(), wintypes.DWORD()
    rc = wlan.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle))
    if rc:
        return fail.format(f"무선랜 서비스 오류 {rc}")
    try:
        plist = ctypes.POINTER(InterfaceList)()
        rc = wlan.WlanEnumInterfaces(handle, None, ctypes.byref(plist))
        if rc:
            return fail.format(f"어댑터 목록 오류 {rc}")
        try:
            n = plist.contents.count
            if not n:
                return fail.format("무선랜 어댑터가 없음")
            items = ctypes.cast(ctypes.addressof(plist.contents) + InterfaceList.items.offset,
                                ctypes.POINTER(InterfaceInfo))
            codes = [wlan.WlanScan(handle, ctypes.byref(items[i].guid), None, None, None) for i in range(n)]
        finally:
            wlan.WlanFreeMemory(plist)
    finally:
        wlan.WlanCloseHandle(handle, None)
    if 0 in codes:
        return ""                                   # 어댑터 하나라도 받아들였으면 된 것
    why = "위치 서비스가 꺼져 있음 — 설정 > 개인 정보 > 위치 켜기" if 5 in codes else f"오류 {codes[0]}"
    return fail.format(why)


# ------------------------------------------------------------------ 블루투스
async def scan_ble(seconds: float):
    try:
        from bleak import BleakScanner
    except ImportError:
        return [], "블루투스 탐지에 필요한 bleak 라이브러리가 없습니다 (pip install bleak)"
    found: dict[str, dict] = {}

    def cb(device, adv):
        name = adv.local_name or device.name
        kind, why = classify_ble(name, adv.manufacturer_data or {}, adv.service_data or {})
        prev = found.get(device.address)
        if prev is None:
            found[device.address] = {"address": device.address, "name": name or "", "rssi": adv.rssi,
                                     "kind": kind, "why": why}
            return
        # 한 기기가 여러 종류의 광고를 번갈아 보낸다 → 가장 의심스러운 분류와 가장 센 신호를 남긴다
        if BLE_RANK[kind] > BLE_RANK[prev["kind"]]:
            prev["kind"], prev["why"] = kind, why
        if (adv.rssi or -999) > (prev["rssi"] or -999):
            prev["rssi"] = adv.rssi
        if name and not prev["name"]:
            prev["name"] = name
    try:
        scanner = BleakScanner(detection_callback=cb)
        await scanner.start()
        await asyncio.sleep(seconds)
        await scanner.stop()
    except Exception as e:  # noqa: BLE001
        return [], f"블루투스를 읽지 못했습니다 (블루투스가 꺼져 있나요?): {e}"
    return list(found.values()), ""


# ------------------------------------------------------------------ 감시
class Monitor(threading.Thread):
    """emit(level, who, text) 로 감독 기록에 알림을 남긴다."""

    def __init__(self, emit, demo: bool = False):
        super().__init__(daemon=True)
        self.emit = emit
        self.demo = demo
        self.lock = threading.RLock()
        self.mode = "off"                   # off | baseline | watch | seated
        self.baseline_end = 0
        self.known_ble: set[str] = set()
        self.known_wifi: set[str] = set()
        self.base_phone_ble = 0
        self.base_at = 0                    # 빈 교실 기준선을 다 잰 시각. 0 = 잰 적 없음 ('휴대폰류 0개로 쟀다'와 구분한다)
        self.seated: dict | None = None     # 착석 기준선 (시험 시작 시점). 아직 없으면 None
        self.seated_end = 0
        self.seat_tmp = {"wifi": set(), "keys": {}, "phones": []}   # keys = {판별 이유: 한 바퀴에 잡힌 최대 개수}
        self.phones: deque[int] = deque(maxlen=PHONE_ROUNDS)
        self.suspects: dict[str, dict] = {}
        self.throttle: dict[str, int] = {}
        self.errors = {"ble": "", "wifi": ""}
        self.last: dict = {}
        self.rounds = 0
        self.fake_until = 0

    # ---- 감독관 조작
    def command(self, action: str, seconds: float = 60, addr: str = ""):
        with self.lock:
            if action == "baseline":
                self.known_ble.clear(); self.known_wifi.clear(); self.suspects.clear(); self.throttle.clear()
                self.base_phone_ble = 0
                self.base_at = 0
                self.seated = None
                self.phones.clear()
                self.mode = "baseline"
                self.baseline_end = now_ms() + int(seconds * 1000)
                self.emit("info", "", f"기준선 측정 시작 ({seconds:g}초) — 학생이 들어오기 전 빈 교실에서")
            elif action == "seated":
                if self.mode not in ("watch", "seated"):
                    return                  # 감시 중일 때만 잰다 (꺼져 있거나 빈 교실 기준선을 재는 중이면 건너뜀)
                self.seated = None          # 다시 재는 동안에는 '새로 켜짐' 표시를 하지 않는다
                self.seat_tmp = {"wifi": set(), "keys": {}, "phones": []}
                self.mode = "seated"
                self.seated_end = now_ms() + int(seconds * 1000)
                self.emit("info", "", f"착석 기준선 측정 시작 ({seconds:g}초) — 학생이 모두 앉은 지금의 신호를 "
                                      "'시험 시작 시점'으로 기록합니다")
            elif action == "watch":
                self.mode = "watch"
                self.emit("info", "", "신호 감시 시작" + ("" if self.known_wifi or self.known_ble
                                                     else " (기준선 없이 — 원래 있던 기기도 알릴 수 있음)"))
            elif action == "stop":
                self.mode = "off"
                self.phones.clear()         # 다시 켰을 때 멈추기 전 개수를 '연속'으로 이어 세지 않는다
                self.emit("info", "", "신호 감시 멈춤")
            elif action == "ignore" and addr in self.suspects:
                s = self.suspects[addr]
                s["ignored"] = True
                self.emit("info", s["name"] or "(이름 없음)", f"감독관이 확인 후 무시: {s['kindKo']}")
            elif action == "fake" and self.demo:
                self.fake_until = now_ms() + 120_000
                if self.mode == "off":
                    self.mode = "watch"
                self.emit("info", "", "[시연] 가짜 AI 글라스·무선 이어폰·핫스팟 신호를 2분 동안 넣습니다")

    def public(self) -> dict:
        with self.lock:
            t = now_ms()
            order = {"staying": 0, "passing": 1, "base": 2, "ignored": 3}
            items = []
            for s in self.suspects.values():
                state = "ignored" if s.get("ignored") else "base" if s["base"] else "staying" if s["alerted"] else "passing"
                items.append(s | {"state": state, "live": t - s["lastSeen"] < LIVE_MS})
            items.sort(key=lambda s: (order[s["state"]], not s["live"], -s["lastSeen"]))
            seated = self.seated and {"at": self.seated["at"], "wifi": len(self.seated["wifi"]),
                                      "bleSuspects": sum(self.seated["keys"].values()),
                                      "phoneBle": self.seated["phoneBle"]}
            return {"mode": self.mode, "baselineEnd": self.baseline_end, "seatedEnd": self.seated_end,
                    "rounds": self.rounds, "errors": self.errors, "last": self.last, "demo": self.demo,
                    "baseline": {"at": self.base_at, "ble": len(self.known_ble), "wifi": len(self.known_wifi),
                                 "phoneBle": self.base_phone_ble},
                    "seated": seated,
                    "suspects": items[:40]}

    # ---- 돌기
    def run(self):
        asyncio.run(self.loop())

    async def loop(self):
        while True:
            if self.mode == "off":
                await asyncio.sleep(0.5)
                continue
            t0 = time.time()
            rescan_err, asked = "", 0.0
            if self.mode != "watch" or self.rounds % WIFI_RESCAN_ROUNDS == 0:
                rescan_err = await asyncio.to_thread(request_wifi_scan)
                asked = time.time()
            ble, be = await scan_ble(BLE_SECONDS)       # 와이파이 검색은 블루투스를 듣는 동안 끝난다
            if asked and not rescan_err:                # 블루투스가 일찍 끝났을 때만 남은 시간을 기다린다
                await asyncio.sleep(max(0.0, WIFI_SCAN_WAIT - (time.time() - asked)))
            wifi, we = await asyncio.to_thread(scan_wifi)
            if rescan_err and not we:                   # 목록 자체를 못 읽었으면 그 오류가 이미 알려 준다
                with self.lock:
                    if self.once("rescan", 1_800_000):
                        self.emit("warn", "", rescan_err)
            for w in wifi:
                w["kind"], w["why"] = classify_wifi(w["ssid"], w["bssid"])
            if self.fake_until > now_ms():
                ble.append({"address": "FA:KE:00:00:00:01", "name": "Ray-Ban Meta (시연)", "rssi": -57,
                            "kind": "glasses", "why": "블루투스 제조사 번호 0x0D53 Luxottica (Ray-Ban·Oakley Meta)"})
                ble.append({"address": "FA:KE:00:00:00:03", "name": "AirPods (시연)", "rssi": -66,
                            "kind": "earbuds", "why": "Apple 근접 페어링 신호 (AirPods·Beats 계열 이어폰)"})
                wifi.append({"ssid": "홍길동의 iPhone (시연)", "bssid": "fa:ke:00:00:00:02", "signal": 72,
                             "kind": "hotspot", "why": "와이파이 이름 '홍길동의 iPhone'"})
            try:
                self.process(ble, be, wifi, we)
            except Exception as e:  # noqa: BLE001
                self.emit("warn", "", f"신호 처리 오류: {e}")
            await asyncio.sleep(max(0.5, INTERVAL - (time.time() - t0)))

    def once(self, key: str, every_ms: int) -> bool:
        t = now_ms()
        if t - self.throttle.get(key, 0) < every_ms:
            return False
        self.throttle[key] = t
        return True

    def process(self, ble, be, wifi, we):
        t = now_ms()
        with self.lock:
            for k, msg in (("ble", be), ("wifi", we)):
                if msg and msg != self.errors[k]:
                    self.emit("warn", "", msg)
                self.errors[k] = msg
            self.rounds += 1
            phone_ble = sum(1 for b in ble if b["kind"] == "phone")
            self.last = {"at": t, "ble": len(ble), "phoneBle": phone_ble, "wifi": len(wifi)}

            if self.mode == "baseline":
                self.known_ble |= {b["address"] for b in ble}
                self.known_wifi |= {w["bssid"] for w in wifi}
                self.base_phone_ble = max(self.base_phone_ble, phone_ble)
                for b in ble:
                    if ble_suspect(b):
                        self.see("ble", b, t, base=True)
                if t >= self.baseline_end:
                    self.mode = "watch"
                    self.base_at = t
                    self.emit("info", "", f"기준선 완료 — 블루투스 {len(self.known_ble)}개, 와이파이 {len(self.known_wifi)}개를 "
                                          "'원래 있던 것'으로 기록하고 감시를 시작합니다")
                    n = sum(1 for s in self.suspects.values() if s["kind"] == "glasses")
                    if n:
                        self.emit("warn", "", f"빈 교실에 이미 AI 글라스 의심 신호가 {n}개 있습니다 (VR 기기 등인지 확인)")
                    n = sum(1 for s in self.suspects.values() if s["kind"] == "earbuds")
                    if n:
                        self.emit("warn", "", f"빈 교실에 이미 무선 이어폰 신호가 {n}개 있습니다 "
                                              "(감독관 본인 것이면 케이스에 넣어 닫아 주세요 — 주소가 바뀌면 다시 알립니다)")
                return

            # 블루투스 주소는 수시로 바뀌므로 '같은 이유로 지금 몇 개가 잡히나'로 센다
            ble_now = Counter(b["why"] for b in ble if ble_suspect(b))
            if self.mode == "seated":                       # 재는 동안에도 아래 감시는 계속한다
                self.seat_tmp["wifi"] |= {w["bssid"] for w in wifi}
                for why, n in ble_now.items():
                    self.seat_tmp["keys"][why] = max(self.seat_tmp["keys"].get(why, 0), n)
                self.seat_tmp["phones"].append(phone_ble)

            seated = self.seated                            # 재는 중이거나 아직 안 쟀으면 None
            for b in ble:
                if ble_suspect(b):                          # 착석 때보다 같은 종류가 더 많이 잡히면 새로 켜진 것
                    self.see("ble", b, t, base=b["address"] in self.known_ble,
                             new=seated is not None and ble_now[b["why"]] > seated["keys"].get(b["why"], 0))
            for w in wifi:
                if w["kind"] in ("hotspot", "hotspot?") and w["bssid"] not in self.known_wifi:
                    self.see("wifi", w, t, base=False,
                             new=seated is not None and w["bssid"] not in seated["wifi"])
            self.phones.append(phone_ble)
            if seated is not None:
                if (len(self.phones) == PHONE_ROUNDS and min(self.phones) >= seated["phoneBle"] + PHONE_RISE
                        and self.once("phones-exam", 600_000)):
                    self.emit("warn", "", f"시험 중 휴대폰류 블루투스가 착석 때 {seated['phoneBle']}개에서 "
                                          f"{min(self.phones)}개 이상으로 늘었습니다 "
                                          "(시험 중에 켜진 휴대폰·무선 이어폰이 있을 수 있음)")
            elif (self.base_at and len(self.phones) == PHONE_ROUNDS      # 빈 교실 기준선을 쟀을 때만 (0개로 잰 것도 포함)
                  and min(self.phones) >= self.base_phone_ble + PHONE_RISE_PRE and self.once("phones", 600_000)):
                self.emit("warn", "", f"휴대폰류 블루투스가 빈 교실 기준선 {self.base_phone_ble}개에서 "
                                      f"{min(self.phones)}개 이상으로 늘었습니다 "
                                      "(전원이 켜진 휴대폰·무선 이어폰이 있을 수 있음)")
            if self.mode == "seated" and t >= self.seated_end:
                self.finish_seated(t)

    def finish_seated(self, t: int):
        """착석 기준선을 확정한다.

        와이파이: 이 시점까지 한 번이라도 보인 주소는 '시험 전부터 있던 것' (목록에서 잠깐 빠졌다 돌아와도 새 기기가 아님).
        블루투스: 재는 동안 같은 이유로 한 바퀴에 잡힌 최대 개수. 시험 전에 썼다가 넣어 둔 이어폰은 세지 않는다
                  (시험 중에 다시 꺼내면 새로 켜진 것으로 잡아야 하므로).
        """
        tmp = self.seat_tmp
        staying = [s for s in self.suspects.values()
                   if s["alerted"] and not s["base"] and not s.get("ignored") and t - s["lastSeen"] < LIVE_MS]
        for s in self.suspects.values():
            s["new"] = False
            if s["src"] == "wifi":
                tmp["wifi"].add(s["addr"])
        self.seated = {"at": t, "wifi": tmp["wifi"], "keys": tmp["keys"], "phoneBle": max(tmp["phones"], default=0)}
        self.phones.clear()
        self.mode = "watch"
        self.emit("info", "", f"착석 기준선 완료 — 와이파이 {len(tmp['wifi'])}개, 휴대폰류 블루투스 "
                              f"{self.seated['phoneBle']}개, 이어폰·글라스 신호 {sum(tmp['keys'].values())}개를 "
                              "'시험 시작 시점'으로 기록했습니다. "
                              "지금부터 새로 나타나는 신호는 '시험 중 새로 켜짐'으로 알립니다")
        if staying:
            names = ", ".join(s["name"] or s["kindKo"] for s in staying[:3])
            self.emit("warn", "", f"착석 시점에 이미 머무는 의심 신호가 {len(staying)}개 있습니다 — 확인하세요: {names}")

    def see(self, src: str, d: dict, t: int, base: bool, new: bool = False):
        """의심 신호 하나를 기록하고, 충분히 머물렀으면 알린다. new = 착석 기준선 뒤에 처음 나타남."""
        addr = d["address"] if src == "ble" else d["bssid"]
        sig = d["rssi"] if src == "ble" else d["signal"]
        strength = ble_strength(sig) if src == "ble" else wifi_strength(sig)
        s = self.suspects.get(addr)
        if s is None:
            s = self.suspects[addr] = {
                "addr": addr, "src": src, "kind": d["kind"], "kindKo": KIND_KO[d["kind"]],
                "name": (d.get("name") if src == "ble" else d.get("ssid")) or "", "why": d["why"],
                "firstSeen": t, "lastSeen": t, "seen": 0, "base": base, "alerted": False, "new": new}
        if t - s["lastSeen"] > GAP_RESET_MS:
            s["seen"] = 0                           # 사라졌다가 다시 나타남 → 처음부터 다시 센다
        s["seen"] += 1
        s.update({"lastSeen": t, "signal": sig, "unit": "dBm" if src == "ble" else "%",
                  "strength": strength, "band": BAND[strength], "need": NEED_ROUNDS[strength]})
        if not s["alerted"]:
            # 알릴 때까지는 매번 다시 본다: 원래 있던 기기가 주소를 바꾸는 순간에는 옛 주소와 새 주소가 한 바퀴에
            # 같이 잡혀 개수가 잠깐 늘어 보이는데, 다음 바퀴에 도로 줄어들면 새 기기가 아니다.
            s["new"] = new
        if base or s.get("ignored") or s["alerted"] or self.mode not in ("watch", "seated"):
            return
        if s["kind"] != "glasses" and strength == 0:
            return                                  # 약한 핫스팟은 이웃 건물·복도에 흔해서 알리지 않는다
        if s["seen"] < NEED_ROUNDS[strength]:
            return                                  # 아직 '지나가는 신호'
        s["alerted"] = True
        # 블루투스 주소는 수시로 바뀐다 → 같은 이유의 알림은 5분에 한 번만.
        # 다만 '시험 중 새로 켜짐'은 그 전에 나간 같은 이유의 평범한 알림에 가려지지 않게 따로 센다.
        if not self.once(f"{s['kind']}|{s['why']}|{s['name']}|{s['new']}", 300_000):
            return
        stay = max(1, round((t - s["firstSeen"]) / 1000))
        # 시험 중에 새로 켜진 것은 이름이 평범해도(임의 주소뿐이어도) 아주 가까우면 경고로 올린다.
        # 중간 세기까지 올리면, Windows가 목록을 늦게 갱신해 뒤늦게 보인 이웃 공유기가 경고로 나온다.
        # 무선 이어폰은 시험 전에는 흔하므로 '주의', 시험 중에 새로 켜지면 중간 세기부터 경고.
        level = "alert" if ((s["kind"] in ("glasses", "hotspot") and strength >= 1)
                            or (s["new"] and (strength == 2 or s["kind"] == "earbuds"))) else "warn"
        tag = "시험 중 새로 켜짐 · " if s["new"] else ""
        self.emit(level, s["name"] or "(이름 없음)",
                  f"{s['kindKo']} — {tag}{s['why']} · 신호 {sig}{s['unit']} ({s['band']}) · {stay}초째 머무는 중")
