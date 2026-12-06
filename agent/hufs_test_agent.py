"""HUFS Test Agent — 시험 도우미 프로그램 (학생 PC에서 실행)

하는 일
  1) 시험 전: 금지 프로그램(AI 프로그램, 원격 제어, 화면 녹화·공유, 메신저)이 켜져 있는지 검사해
             시험 화면에 보여 줍니다. 학생이 시험 화면에서 [종료]를 누르면 그 프로그램을 끕니다.
  2) 시험 중: 금지 프로그램이 새로 켜지면 자동으로 끄고 감독관 화면에 기록합니다.
  3) 브라우저 창 제목에 AI 사이트 이름이 보이면 알립니다 (끄지는 않습니다).
  4) 소명용 화면 기록: 시험 중 화면을 몇 초 간격으로 찍어 '이 PC에만' 저장합니다 (서버로 보내지 않음).
     나중에 감독관이 소명을 요청하고 학생이 시험 사이트에서 [소명 자료 제출]을 누르면, 그때 이 프로그램이
     이 시험의 화면 기록을 zip 하나로 묶어 보냅니다. 학생이 누르지 않으면 보내지 않습니다.
  5) 자리 위치 찾기: 시험 중 감독관 노트북이 의심 기기(AI 글라스·무선 이어폰·핫스팟)를 잡으면,
     감독 서버가 알려 준 그 기기의 신호 세기만 이 PC에서 잽니다. 여러 자리의 세기를 비교해 어느 자리 근처인지 찾습니다.
  6) 의심 기기 찾기: 감독 서버를 클라우드에 올려 교실에 감독관 노트북의 신호 탐지가 없을 때는, 서버가 요청하는
     동안(시험에 입장해 있고 신호 감시가 켜져 있을 때) 이 PC가 직접 주변을 듣고 AI 글라스·무선 이어폰·
     휴대폰 핫스팟으로 보이는 신호만 골라 보냅니다.

보내는 것 / 보내지 않는 것
  - 감독 서버로 보내는 것: 금지 목록에 걸린 프로그램의 이름·실행 파일 이름·창 제목, 시험 화면 대신 앞에 둔 창,
    이 PC의 이름, 의심 기기(AI 글라스·무선 이어폰·휴대폰 핫스팟으로 보이는 것)의 종류·까닭·신호 세기와
    서버가 준 값으로 가린 주소, 휴대폰으로 보이는 블루투스의 개수
  - 보내지 않는 것: 화면 기록, 답안 타이핑 이력, 키 입력, 파일, 금지 목록에 없는 프로그램 목록,
    주변 기기·와이파이의 이름, 기기의 실제 주소, 의심 기기가 아닌 주변 기기·와이파이 목록
     (화면 기록은 이 PC에만 저장되고, 학생이 [소명 자료 제출]을 누르기 전에는 아무 데도 가지 않습니다)

실행
  python hufs_test_agent.py --server http://<감독 서버 주소>:8780
  python hufs_test_agent.py --server ... --dry-run     연습 모드: 검사·보고만 하고 아무것도 끄지 않음
  python hufs_test_agent.py --server ... --no-record    소명용 화면 기록을 끔
  python hufs_test_agent.py --radio-check               이 PC가 블루투스·와이파이 신호를 들을 수 있는지만 확인하고 끝냄

  HUFS-Test-Agent.exe (Python 없이 실행되는 파일, build_agent_exe.bat 으로 만듦)
    시험 사이트에서 내려받으면 파일 이름에 감독 서버 주소가 들어 있어 (예: HUFS-Test-Agent_192.168.0.5_8780.exe)
    그냥 실행하면 그 서버로 연결됩니다. 이름에 주소가 없으면 실행할 때 주소를 묻습니다. 위 옵션도 똑같이 쓸 수 있습니다.

Python 기본 기능으로 동작합니다. 화면 기록을 켜려면 Pillow가 필요합니다 (pip install pillow, exe 에는 들어 있음).
자리 위치 찾기의 블루투스 부분은 bleak 가 필요합니다 (pip install bleak, exe 에는 들어 있음 — 없으면 와이파이만 잽니다).
Windows에서 동작합니다.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

VERSION = "0.4.0"
IS_WIN = platform.system() == "Windows"
FROZEN = bool(getattr(sys, "frozen", False))         # exe 로 만든 것(HUFS-Test-Agent.exe)을 실행 중인가
DEFAULT_SERVER = "http://localhost:8780"

# 어떤 규칙이 와도 절대 끄지 않는 것: Windows 자체, 이 프로그램, 시험을 보는 브라우저
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "whale.exe", "brave.exe", "opera.exe", "iexplore.exe"}
PROTECTED = BROWSERS | {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "conhost.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe",
    "python.exe", "pythonw.exe", "py.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "runtimebroker.exe", "applicationframehost.exe", "taskmgr.exe",
    "securityhealthservice.exe", "msmpeng.exe", "spoolsv.exe", "audiodg.exe", "msedgewebview2.exe",
    "textinputhost.exe", "lockapp.exe", "systemsettings.exe", "wudfhost.exe", "dllhost.exe", "widgets.exe",
}
# '시험 중 다른 창' 판단에서 무시할 것: 시스템·콘솔·파이썬 (브라우저는 제외 — 시험 창만 따로 가린다)
FG_IGNORE = PROTECTED - BROWSERS


def stamp() -> str:
    return time.strftime("%H:%M:%S")


def say(msg: str):
    print(f"[{stamp()}] {msg}", flush=True)


# ====================================================================== Windows
class Win:
    """프로세스 목록, 실행 파일 정보, 창 제목, 프로세스 종료 — Windows 기본 기능(ctypes)만 쓴다."""

    def __init__(self):
        from ctypes import wintypes as wt
        self.wt = wt
        k = self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u = self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        v = self.ver = ctypes.WinDLL("version", use_last_error=True)

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                        ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260)]
        self.PE = PROCESSENTRY32W
        k.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
        k.Process32FirstW.restype = k.Process32NextW.restype = wt.BOOL
        k.CloseHandle.argtypes = (wt.HANDLE,)
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
        k.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
        k.QueryFullProcessImageNameW.restype = wt.BOOL
        k.TerminateProcess.argtypes = (wt.HANDLE, wt.UINT)
        k.TerminateProcess.restype = wt.BOOL
        v.GetFileVersionInfoSizeW.argtypes = (wt.LPCWSTR, ctypes.POINTER(wt.DWORD))
        v.GetFileVersionInfoSizeW.restype = wt.DWORD
        v.GetFileVersionInfoW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID)
        v.GetFileVersionInfoW.restype = wt.BOOL
        v.VerQueryValueW.argtypes = (wt.LPCVOID, wt.LPCWSTR, ctypes.POINTER(wt.LPVOID), ctypes.POINTER(wt.UINT))
        v.VerQueryValueW.restype = wt.BOOL
        self.ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = (self.ENUM, wt.LPARAM)
        u.IsWindowVisible.argtypes = (wt.HWND,)
        u.GetWindowTextLengthW.argtypes = (wt.HWND,)
        u.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
        u.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
        u.GetForegroundWindow.restype = wt.HWND
        u.GetForegroundWindow.argtypes = ()
        self.INVALID = ctypes.c_void_p(-1).value

    def processes(self, with_parent: bool = False) -> list[tuple]:
        snap = self.k32.CreateToolhelp32Snapshot(0x00000002, 0)          # TH32CS_SNAPPROCESS
        if not snap or snap == self.INVALID:
            return []
        pe = self.PE()
        pe.dwSize = ctypes.sizeof(pe)
        out = []
        try:
            ok = self.k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                row = (int(pe.th32ProcessID), pe.szExeFile)
                out.append(row + (int(pe.th32ParentProcessID),) if with_parent else row)
                ok = self.k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            self.k32.CloseHandle(snap)
        return out

    def path(self, pid: int) -> str:
        h = self.k32.OpenProcess(0x1000, False, pid)                      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = self.wt.DWORD(1024)
            return buf.value if self.k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        finally:
            self.k32.CloseHandle(h)

    def file_info(self, path: str) -> dict:
        """실행 파일 속에 적힌 제품 이름·원본 파일 이름. 파일 이름을 바꿔도 이 값은 그대로다."""
        wt, v = self.wt, self.ver
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not v.GetFileVersionInfoW(path, 0, size, buf):
            return {}
        p, n = wt.LPVOID(), wt.UINT()
        langs = []
        if v.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(n)) and n.value >= 4:
            arr = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort))
            for i in range(0, n.value // 2 - 1, 2):
                langs.append((arr[i], arr[i + 1]))
        langs += [(0x0409, 0x04B0), (0x0409, 0x04E4), (0x0412, 0x04B0), (0x0000, 0x04B0)]
        out = {}
        for key in ("ProductName", "OriginalFilename"):
            for lang, cp in langs:
                sub = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{key}"
                if v.VerQueryValueW(buf, sub, ctypes.byref(p), ctypes.byref(n)) and n.value and p.value:
                    out[key] = ctypes.wstring_at(p.value).strip()
                    break
        return out

    def windows(self) -> list[tuple[int, str]]:
        res = []
        u, wt = self.u32, self.wt

        def cb(hwnd, _):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, buf, n + 1)
                    pid = wt.DWORD()
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    res.append((int(pid.value), buf.value))
            return True
        u.EnumWindows(self.ENUM(cb), 0)
        return res

    def terminate(self, pid: int) -> bool:
        h = self.k32.OpenProcess(0x0001, False, pid)                      # PROCESS_TERMINATE
        if not h:
            return False
        try:
            return bool(self.k32.TerminateProcess(h, 1))
        finally:
            self.k32.CloseHandle(h)

    def foreground(self):
        """지금 '앞에 떠 있는' 창의 (실행 파일 이름, 창 제목). 키 입력은 보지 않는다."""
        h = self.u32.GetForegroundWindow()
        if not h:
            return None
        n = self.u32.GetWindowTextLengthW(h)
        title = ""
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            self.u32.GetWindowTextW(h, buf, n + 1)
            title = buf.value
        pid = self.wt.DWORD()
        self.u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        path = self.path(int(pid.value))
        exe = os.path.basename(path).lower() if path else ""
        return (exe, title)


# ====================================================================== 검사
class Scanner:
    def __init__(self, win: Win):
        self.win = win
        self.by_exe: dict[str, dict] = {}
        self.by_product: dict[str, dict] = {}
        self.win_rules: list[tuple[dict, list[str]]] = []
        self.pid_info: dict[int, tuple[str, dict]] = {}      # pid → (실행 파일 이름, 파일 정보)
        self.path_info: dict[str, dict] = {}

    def set_rules(self, rules: list[dict]):
        self.by_exe, self.by_product, self.win_rules = {}, {}, []
        for r in rules:
            for e in r.get("exe") or []:
                e = e.strip().lower()
                if e and e not in PROTECTED:
                    self.by_exe[e] = r
            for p in r.get("product") or []:
                if p.strip():
                    self.by_product[p.strip().lower()] = r
            kws = [w.strip().lower() for w in r.get("window") or [] if w.strip()]
            if kws:
                self.win_rules.append((r, kws))

    def info(self, pid: int, exe: str) -> dict:
        hit = self.pid_info.get(pid)
        if hit and hit[0] == exe:
            return hit[1]
        path = self.win.path(pid)
        info = {}
        if path:
            if path not in self.path_info:
                try:
                    self.path_info[path] = self.win.file_info(path)
                except OSError:
                    self.path_info[path] = {}
            info = self.path_info[path]
        self.pid_info[pid] = (exe, info)
        return info

    def scan(self) -> list[dict]:
        rows = self.win.processes(with_parent=True)
        procs = [(pid, exe) for pid, exe, _ in rows]
        me = os.getpid()
        exe_of = {pid: exe.lower() for pid, exe in procs}
        # 이 프로그램을 실행한 프로그램(명령 창 등 부모·조상)은 건드리지 않는다
        parent_of, mine, cur = {pid: ppid for pid, _, ppid in rows}, {me}, me
        while cur in parent_of and parent_of[cur] not in mine and parent_of[cur] in exe_of:
            cur = parent_of[cur]
            mine.add(cur)
        for pid in [p for p in self.pid_info if p not in exe_of]:
            del self.pid_info[pid]
        found: dict[str, dict] = {}
        for pid, exe in procs:
            low = exe.lower()
            if pid in (0, 4) or pid in mine or low in PROTECTED:
                continue
            rule, how = self.by_exe.get(low), "실행 파일 이름"
            if rule is None:
                info = self.info(pid, low)
                orig = info.get("OriginalFilename", "").lower()
                if orig.endswith(".mui"):                    # Windows 기본 프로그램은 'ping.exe.mui'처럼 적혀 있다
                    orig = orig[:-4]
                if orig and not orig.endswith(".exe"):
                    orig += ".exe"
                if orig and orig != low and orig in self.by_exe:
                    rule, how = self.by_exe[orig], f"이름을 바꾼 파일 (원래 이름 {orig})"
                elif info.get("ProductName", "").lower() in self.by_product:
                    rule, how = self.by_product[info["ProductName"].lower()], "파일 속 제품 이름"
            if rule is None:
                continue
            m = found.setdefault(rule["id"], {"key": rule["id"], "name": rule["name"], "category": rule["category"],
                                              "kind": "process", "exe": exe, "count": 0, "how": how, "title": "",
                                              "pids": []})
            m["count"] += 1
            m["pids"].append(pid)
        if self.win_rules:
            for pid, title in self.win.windows():
                if exe_of.get(pid) not in BROWSERS:
                    continue
                low = title.lower()
                if "hufs test agent" in low:                 # 시험 사이트 자기 창은 뺀다
                    continue
                for rule, kws in self.win_rules:
                    if any(k in low for k in kws):
                        key = rule["id"] + ":w"
                        if key not in found:
                            found[key] = {"key": key, "name": rule["name"], "category": rule["category"],
                                          "kind": "window", "exe": exe_of[pid], "count": 1, "how": "브라우저 창 제목",
                                          "title": title[:80], "pids": []}
                        break
        return list(found.values())

    def kill(self, match: dict) -> bool:
        """금지 프로그램 하나(같은 이름의 프로세스 전부)를 끈다. 지금도 같은 이름으로 떠 있는 것만."""
        now = dict(self.win.processes())
        ok_any = False
        for pid in match["pids"]:
            exe = now.get(pid, "")
            if exe and exe.lower() == match["exe"].lower() and exe.lower() not in PROTECTED:
                ok_any = self.win.terminate(pid) or ok_any
        return ok_any


# ====================================================================== 소명용 화면 기록
def _safe(s: str) -> str:
    out = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(s))
    return out[:40] or "x"


class Recorder:
    """시험 중 화면을 몇 초 간격으로 찍어 '이 PC에만' 저장한다 (소명용 블랙박스).
       서버로 전송하지 않는다. 끝나면 zip 하나로 묶어 두고, 학생이 원할 때 직접 제출한다."""

    def __init__(self, base_dir: Path, interval: float, scale: float):
        self.base = base_dir
        self.interval = max(1.0, interval)
        self.scale = min(1.0, max(0.2, scale))
        self.session = None          # (exam_id, student_no)
        self.folder = None
        self.frames = 0
        self.zip_path = None
        self._thread = None
        self._stop = None
        self._warned = False
        try:
            from PIL import ImageGrab  # noqa: F401
            self.available = True
        except Exception:             # noqa: BLE001
            self.available = False

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, exam_id: str, student_no: str):
        if not self.available:
            return
        self.session = (exam_id, student_no)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.folder = self.base / f"{_safe(student_no)}_{_safe(exam_id)}_{stamp}"
        (self.folder / "frames").mkdir(parents=True, exist_ok=True)
        self.frames = 0
        self.zip_path = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        from PIL import ImageGrab
        while not self._stop.is_set():
            t0 = time.time()
            try:
                img = ImageGrab.grab()
                if self.scale < 1:
                    img = img.resize((max(1, int(img.width * self.scale)), max(1, int(img.height * self.scale))))
                self.frames += 1
                img.convert("RGB").save(self.folder / "frames" / f"{self.frames:05d}_{time.strftime('%H%M%S')}.jpg",
                                        "JPEG", quality=35)
            except Exception as e:    # noqa: BLE001
                if not self._warned:
                    self._warned = True
                    say(f"화면 기록 중 문제가 생겼습니다 (계속 시도): {e}")
            self._stop.wait(max(0.5, self.interval - (time.time() - t0)))

    def stop(self) -> Path | None:
        if self._thread and self._stop:
            self._stop.set()
            self._thread.join(timeout=4)
        self._thread = None
        if self.folder and self.frames and not self.zip_path:
            self.zip_path = self._zip()
        return self.zip_path

    def bundle(self, exam_id: str, student_no: str) -> tuple[Path | None, int]:
        """이 시험·이 학생의 화면 기록을 zip 하나로 묶는다 (도우미를 다시 켜서 기록이 여러 묶음이면 모두).
        기록 중이면 지금까지의 장면까지. 돌려주는 것: (zip 경로, 장면 수). 기록이 없으면 (None, 0)."""
        prefix = f"{_safe(student_no)}_{_safe(exam_id)}_"
        dirs = sorted(d for d in self.base.glob(prefix + "*") if d.is_dir() and any((d / "frames").glob("*.jpg")))
        if not dirs:
            return None, 0
        out = self.base / f"{prefix}소명제출.zip"
        n = 0
        try:
            with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:      # jpg 는 이미 압축돼 있다
                for d in dirs:
                    for f in sorted((d / "frames").glob("*.jpg")):
                        z.write(f, f"{d.name}/{f.name}")
                        n += 1
                z.writestr("정보.txt",
                           f"HUFS Test Agent 화면 기록 (소명용)\n시험: {exam_id}\n학번: {student_no}\n"
                           f"기록 묶음: {len(dirs)}개 · 장면 수: {n}장 (약 {self.interval:g}초 간격)\n"
                           f"만든 시각: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                           "\n※ 학생이 시험 사이트에서 [소명 자료 제출]을 눌러 보낸 자료입니다.\n")
        except OSError as e:
            say(f"화면 기록을 묶지 못했습니다: {e}")
            return None, 0
        return out, n

    def _zip(self) -> Path | None:
        zp = self.folder.parent / (self.folder.name + ".zip")
        try:
            with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("정보.txt",
                           f"HUFS Test Agent 화면 기록 (소명용)\n시험: {self.session[0]}\n학번: {self.session[1]}\n"
                           f"장면 수: {self.frames}장 (약 {self.interval:g}초 간격)\n만든 시각: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                           "\n※ 이 PC에만 저장된 자료입니다. 학생이 소명을 위해 직접 제출하기 전에는 아무 데도 전송되지 않습니다.\n")
                for f in sorted((self.folder / "frames").glob("*.jpg")):
                    z.write(f, f"frames/{f.name}")
            return zp
        except OSError as e:
            say(f"화면 기록을 zip으로 묶지 못했습니다: {e}")
            return None


# ====================================================================== 자리 위치 찾기 (의심 기기의 신호 세기)
RADIO_BLE_SECONDS = 4.0       # 한 번에 블루투스를 듣는 시간
RADIO_ROUND = 5.0             # 한 바퀴 (이 간격으로 다시 잰다)
RADIO_WIFI_EVERY = 3          # 와이파이 '새로 검색' 요청은 3바퀴에 한 번 (검색하는 동안 이 PC의 통신이 잠깐 느려질 수 있다)
RADIO_MAX = 12                # 한 번에 재는 기기 수


class RadioEar:
    """감독관 노트북이 잡은 의심 기기가 '어느 자리 근처인지' 찾을 수 있게, 그 기기의 신호 세기를 이 PC에서 잰다.

    - 감독 서버가 알려 준 주소(시험 중이고 의심 기기가 있을 때만 옴)의 세기만 잰다. 목록이 비면 아무것도 듣지 않는다.
    - 보내는 것은 '주소 → 신호 세기' 뿐이다. 기기 이름, 그 밖의 주변 기기·와이파이 목록은 보내지 않는다.
    - 블루투스는 bleak 가 있어야 듣는다 (exe 에는 들어 있음). 없거나 블루투스가 꺼져 있으면 와이파이만 잰다.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.targets = {"ble": set(), "wifi": set()}
        self.result = None                          # 마지막으로 잰 것 {"seq", "ble": {주소: dBm}, "wifi": {주소: %}}
        self.seq = self.sent = self.rounds = 0
        self.can = {"ble": None, "wifi": None}      # 들을 수 있나 (None = 아직 해 보지 않음)
        self._thread = None

    def set_targets(self, t) -> None:
        t = t if isinstance(t, dict) else {}
        new = {k: {str(a).lower() for a in (t.get(k) or []) if isinstance(a, str) and len(a) <= 40}
               for k in ("ble", "wifi")}
        new = {k: set(sorted(v)[:RADIO_MAX]) for k, v in new.items()}
        with self.lock:
            was = bool(self.targets["ble"] or self.targets["wifi"])
            self.targets = new
        now = bool(new["ble"] or new["wifi"])
        if now and not was:
            say("감독관 노트북이 의심 기기 신호를 잡았습니다 - 어느 자리 근처인지 찾도록 그 기기의 신호 세기를 잽니다 "
                "(기기 이름·다른 신호는 보내지 않음)")
        if now and not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def take(self) -> dict | None:
        """새로 잰 결과가 있으면 한 번만 돌려준다 (서버에 보낼 것)."""
        with self.lock:
            if self.result and self.result["seq"] != self.sent:
                self.sent = self.result["seq"]
                return {"ble": self.result["ble"], "wifi": self.result["wifi"]}
        return None

    def _mark(self, kind: str, ok: bool, why: str = "") -> None:
        if self.can[kind] != ok:
            if not ok:
                say(("블루투스" if kind == "ble" else "와이파이") + f" 신호 세기를 잴 수 없습니다 - {why}")
            self.can[kind] = ok

    def _loop(self) -> None:
        while True:
            with self.lock:
                ble_t, wifi_t = set(self.targets["ble"]), set(self.targets["wifi"])
            if not (ble_t or wifi_t):
                time.sleep(1.0)                     # 잴 것이 없으면 아무것도 듣지 않고 기다린다
                continue
            t0 = time.time()
            asked = bool(wifi_t) and self.rounds % RADIO_WIFI_EVERY == 0 and wifi_rescan() == ""
            ble = self.ble(ble_t) if ble_t else {}
            wifi = {}
            if wifi_t:
                if asked:                           # 새로 검색한 목록이 다 채워질 때까지 (약 3초)
                    time.sleep(max(0.0, 4.0 - (time.time() - t0)))
                wifi = self.wifi(wifi_t)
            self.rounds += 1
            with self.lock:
                self.seq += 1
                self.result = {"seq": self.seq, "ble": ble, "wifi": wifi}
            time.sleep(max(0.5, RADIO_ROUND - (time.time() - t0)))

    def ble(self, targets: set | None, seconds: float = RADIO_BLE_SECONDS) -> dict:
        """targets 주소들의 가장 센 신호(dBm). targets=None 이면 들린 것 모두 (--radio-check 에서 개수만 셀 때)."""
        try:
            from bleak import BleakScanner
        except ImportError:
            self._mark("ble", False, "블루투스 탐지 부품(bleak)이 없습니다 (exe 를 쓰거나 pip install bleak)")
            return {}
        found: dict[str, int] = {}

        def cb(device, adv):
            a = (device.address or "").lower()
            if adv.rssi is not None and (targets is None or a in targets):
                found[a] = max(found.get(a, -999), int(adv.rssi))

        async def listen():
            sc = BleakScanner(detection_callback=cb)
            await sc.start()
            await asyncio.sleep(seconds)
            await sc.stop()
        try:
            asyncio.run(listen())
        except Exception as e:                      # noqa: BLE001  블루투스가 꺼져 있거나 어댑터가 없음
            self._mark("ble", False, f"블루투스가 꺼져 있거나 없습니다 ({str(e)[:80]})")
            return {}
        self._mark("ble", True)
        return found

    def wifi(self, targets: set | None) -> dict:
        """targets 주소들의 신호(%). targets=None 이면 보인 것 모두."""
        nets, err = wifi_list()
        if err:
            self._mark("wifi", False, err)
            return {}
        self._mark("wifi", True)
        return {n["bssid"]: n["signal"] for n in nets
                if n["signal"] is not None and (targets is None or n["bssid"] in targets)}


def wifi_list() -> tuple[list[dict], str]:
    """Windows 가 검색해 둔 와이파이 목록 (주소·세기만 쓴다. 이름은 읽어도 보내지 않는다)."""
    if not IS_WIN:
        return [], "Windows 에서만 됩니다"
    import subprocess
    try:
        raw = subprocess.run(["netsh", "wlan", "show", "networks", "mode=bssid"], capture_output=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], f"와이파이 목록을 읽지 못했습니다 ({e})"
    text = ""
    for enc in ("utf-8", "cp949", "mbcs"):
        try:
            text = raw.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if "BSSID" not in text:
        if re.search(r"location|위치", text, re.I):
            return [], "Windows 위치 서비스가 꺼져 있습니다 (설정 > 개인 정보 > 위치)"
        return [], "무선랜이 꺼져 있거나 없습니다"
    nets, cur, ssid = [], None, ""
    for line in text.splitlines():                  # 'BSSID n : 주소' 다음 줄들 중 첫 'nn%' 가 그 주소의 신호
        m = re.match(r"\s*SSID\s+\d+\s*:\s*(.*)$", line)
        if m:                                       # 이 이름은 핫스팟 모양인지 가리는 데만 쓰고 보내지 않는다
            ssid = m.group(1).strip()
            continue
        m = re.match(r"\s*BSSID\s+\d+\s*:\s*([0-9a-fA-F:]{17})", line)
        if m:
            cur = {"bssid": m.group(1).lower(), "signal": None, "ssid": ssid}
            nets.append(cur)
            continue
        m = re.search(r":\s*(\d{1,3})\s*%", line)
        if m and cur is not None and cur["signal"] is None:
            cur["signal"] = int(m.group(1))
    return nets, ""


def wifi_rescan() -> str:
    """Windows 에 '와이파이를 지금 다시 검색하라'고 요청한다 ('' = 요청됨). 안 하면 목록이 오래된 채로 남는다."""
    if not IS_WIN:
        return "Windows 에서만 됩니다"
    from ctypes import wintypes as wt

    class GUID(ctypes.Structure):
        _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]

    class Info(ctypes.Structure):
        _fields_ = [("guid", GUID), ("desc", ctypes.c_wchar * 256), ("state", ctypes.c_uint)]

    class InfoList(ctypes.Structure):
        _fields_ = [("count", wt.DWORD), ("index", wt.DWORD), ("items", Info * 1)]
    try:
        w = ctypes.WinDLL("wlanapi.dll")
    except OSError:
        return "무선랜 기능이 없습니다"
    w.WlanOpenHandle.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.HANDLE)]
    w.WlanEnumInterfaces.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(InfoList))]
    w.WlanScan.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    w.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    w.WlanFreeMemory.restype = None
    w.WlanCloseHandle.argtypes = [wt.HANDLE, ctypes.c_void_p]
    h, ver = wt.HANDLE(), wt.DWORD()
    if w.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(h)):
        return "무선랜 서비스 오류"
    try:
        lst = ctypes.POINTER(InfoList)()
        if w.WlanEnumInterfaces(h, None, ctypes.byref(lst)):
            return "무선랜 어댑터 목록 오류"
        try:
            items = ctypes.cast(ctypes.addressof(lst.contents) + InfoList.items.offset, ctypes.POINTER(Info))
            codes = [w.WlanScan(h, ctypes.byref(items[i].guid), None, None, None) for i in range(lst.contents.count)]
        finally:
            w.WlanFreeMemory(lst)
    finally:
        w.WlanCloseHandle(h, None)
    return "" if 0 in codes else "무선랜 어댑터가 없거나 검색을 받지 않습니다"


# ====================================================================== 의심 기기 찾기 (교실에 감독관 노트북의 신호 탐지가 없을 때)
# 판별 규칙은 감독 서버의 server/signals.py 와 같다 (둘을 함께 고칠 것).
GLASSES_COMPANY = {0x01AB: "Meta Platforms", 0x058E: "Meta Platforms Technologies",
                   0x0D53: "Luxottica (Ray-Ban·Oakley Meta)", 0x03C2: "Snap (Spectacles)"}
GLASSES_NAME = re.compile(r"ray-?ban|rayban|\bmeta\b|oakley|spectacles|rokid|xreal|nreal|even\s*g\d|halliday|"
                          r"brilliant|smart\s*glass|ai\s*glass|안경|글라스", re.I)
EARBUD_NAME = re.compile(r"air\s?pods|\bbuds|buds\d|ear\s?buds?|ear\s?phones?|head\s?phones?|headset|freebuds|linkbuds|"
                         r"wf-\d{3,4}|wh-\d{3,4}|\bbeats\b|powerbeats|에어팟|버즈|이어폰|이어버드", re.I)
APPLE, APPLE_PROXIMITY_PAIRING = 0x004C, 0x07
FAST_PAIR_UUID = "0000fe2c-0000-1000-8000-00805f9b34fb"
QUICK_SHARE = bytes.fromhex("fc128e")
PHONE_COMPANY = {0x004C, 0x0075, 0x00E0, 0x038F}          # Apple, Samsung, Google, Xiaomi
HOTSPOT_NAME = re.compile(r"iphone|ipad|galaxy|androidap|android|hotspot|핫스팟|pixel|redmi|xiaomi|"
                          r"\bnote\s?\d|\bs2\d|direct-", re.I)
INFRA_NAME = re.compile(r"^(kt_|sk_|u\+|olleh|iptime|giga|seoul|public\s*wifi|free_?wifi|eduroam|hufs|"
                        r"lg_|samsung_?tv|\[lg|direct-..-(lg|hp|epson|canon)|dlink|tp-?link|asus|netgear)", re.I)
BLE_RANK = {"glasses": 3, "earbuds": 2, "phone": 1, "other": 0}
SCOUT_ROUND = 10.0            # 한 바퀴 (감독 서버도 10초마다 판단한다)
SCOUT_BLE_SECONDS = 5.0


def classify_ble(name, mfr: dict, service: dict) -> tuple[str, str]:
    """(종류, 까닭). 까닭에는 기기 이름을 넣지 않는다 (보내는 글이므로)."""
    for cid in mfr:
        if cid in GLASSES_COMPANY:
            return "glasses", f"블루투스 제조사 번호 0x{cid:04X} {GLASSES_COMPANY[cid]}"
    if name and GLASSES_NAME.search(name):
        return "glasses", "기기 이름이 AI 글라스 이름 모양"
    apple = bytes(mfr.get(APPLE) or b"")
    if len(apple) >= 2 and apple[0] == APPLE_PROXIMITY_PAIRING:
        return "earbuds", "Apple 근접 페어링 신호 (AirPods·Beats 계열 이어폰)"
    fast_pair = {str(k).lower(): v for k, v in (service or {}).items()}.get(FAST_PAIR_UUID)
    if fast_pair is not None and not bytes(fast_pair).startswith(QUICK_SHARE):
        return "earbuds", "Fast Pair 신호 (이어폰·헤드폰·워치 등 블루투스 액세서리)"
    if name and EARBUD_NAME.search(name):
        return "earbuds", "기기 이름이 이어폰 이름 모양"
    if any(cid in PHONE_COMPANY for cid in mfr):
        return "phone", ""
    return "other", ""


def classify_wifi(ssid: str, bssid: str) -> tuple[str, str]:
    if ssid and HOTSPOT_NAME.search(ssid):
        return "hotspot", "와이파이 이름이 휴대폰 핫스팟 모양 (iPhone·Galaxy 등)"
    if ssid and INFRA_NAME.search(ssid):
        return "wifi", ""
    try:
        if int(bssid.split(":")[0], 16) & 0x02:
            return "hotspot?", "임의 주소(휴대폰 핫스팟에 흔함)"
    except ValueError:
        pass
    return "wifi", ""


class RadioScout:
    """주변에서 AI 글라스·무선 이어폰·휴대폰 핫스팟으로 보이는 신호만 골라 감독 서버로 보낸다.

    - 감독 서버가 요청할 때만 듣는다 (시험에 입장해 있고 신호 감시가 켜져 있을 때). 요청이 없으면 듣지 않는다.
    - 보내는 것: 종류, 까닭(제조사 번호 같은 판별 근거), 신호 세기, 그리고 서버가 준 값으로 가린 주소.
      주소를 가리는 것은 같은 기기를 여러 자리에서 들었는지 맞춰 보기 위해서이고, 실제 주소로 되돌릴 수 없다.
    - 보내지 않는 것: 기기 이름·와이파이 이름, 실제 주소, 의심 기기가 아닌 주변 기기·와이파이 목록.
      휴대폰으로 보이는 블루투스는 개수만 보낸다.
    """

    def __init__(self, ear: "RadioEar"):
        self.ear = ear                              # 들을 수 있나(can) 표시를 같이 쓴다
        self.lock = threading.Lock()
        self.salt = None
        self.result = None
        self.seq = self.sent = self.rounds = 0
        self._thread = None

    def set_scan(self, scan) -> None:
        salt = scan.get("salt") if isinstance(scan, dict) else None
        salt = salt if isinstance(salt, str) and 8 <= len(salt) <= 64 else None
        with self.lock:
            was, self.salt = self.salt, salt
        if salt and not was:
            say("감독 서버의 요청으로 주변의 의심 기기(AI 글라스·무선 이어폰·휴대폰 핫스팟) 신호를 찾습니다 "
                "- 기기 이름·실제 주소·다른 기기 목록은 보내지 않습니다")
        elif was and not salt:
            say("의심 기기 찾기를 멈춥니다")
        if salt and not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def take(self) -> dict | None:
        """새로 들은 결과가 있으면 한 번만 돌려준다 (서버에 보낼 것)."""
        with self.lock:
            if self.result and self.result["seq"] != self.sent:
                self.sent = self.result["seq"]
                return {k: self.result[k] for k in ("ble", "wifi", "phoneBle")}
        return None

    @staticmethod
    def key(salt: str, src: str, addr: str) -> str:
        return src[0] + "-" + hashlib.sha256(f"{salt}|{addr.lower()}".encode()).hexdigest()[:16]

    def _loop(self) -> None:
        while True:
            with self.lock:
                salt = self.salt
            if not salt:
                time.sleep(1.0)
                continue
            t0 = time.time()
            asked = self.rounds % RADIO_WIFI_EVERY == 0 and wifi_rescan() == ""
            ble, phones = self.listen_ble(salt)
            if asked:                                   # 새로 검색한 와이파이 목록이 다 채워질 때까지 (약 3초)
                time.sleep(max(0.0, 4.0 - (time.time() - t0)))
            wifi = self.look_wifi(salt)
            self.rounds += 1
            with self.lock:
                self.seq += 1
                self.result = {"seq": self.seq, "ble": ble, "wifi": wifi, "phoneBle": phones}
            time.sleep(max(0.5, SCOUT_ROUND - (time.time() - t0)))

    def listen_ble(self, salt: str) -> tuple[list[dict], int]:
        try:
            from bleak import BleakScanner
        except ImportError:
            self.ear._mark("ble", False, "블루투스 탐지 부품(bleak)이 없습니다 (exe 를 쓰거나 pip install bleak)")
            return [], 0
        found: dict[str, dict] = {}

        def cb(device, adv):
            a = (device.address or "").lower()
            kind, why = classify_ble(adv.local_name or device.name, adv.manufacturer_data or {}, adv.service_data or {})
            prev = found.get(a)
            if prev is None:
                found[a] = {"kind": kind, "why": why, "v": adv.rssi}
                return
            if BLE_RANK[kind] > BLE_RANK[prev["kind"]]:     # 한 기기가 여러 광고를 번갈아 보낸다 → 가장 의심스러운 것
                prev["kind"], prev["why"] = kind, why
            if adv.rssi is not None and (prev["v"] is None or adv.rssi > prev["v"]):
                prev["v"] = adv.rssi

        async def listen():
            sc = BleakScanner(detection_callback=cb)
            await sc.start()
            await asyncio.sleep(SCOUT_BLE_SECONDS)
            await sc.stop()
        try:
            asyncio.run(listen())
        except Exception as e:                          # noqa: BLE001  블루투스가 꺼져 있거나 어댑터가 없음
            self.ear._mark("ble", False, f"블루투스가 꺼져 있거나 없습니다 ({str(e)[:80]})")
            return [], 0
        self.ear._mark("ble", True)
        out, phones = [], 0
        for a, f in found.items():
            if f["v"] is None:
                continue
            if f["kind"] == "phone":
                phones += 1
            # 서버와 같은 기준: AI 글라스는 모두, 이어폰은 중간 세기(약 6m 안) 이상만
            elif f["kind"] == "glasses" or (f["kind"] == "earbuds" and f["v"] >= -78):
                out.append({"k": self.key(salt, "ble", a), "kind": f["kind"], "why": f["why"], "v": int(f["v"])})
        return out[:30], phones

    def look_wifi(self, salt: str) -> list[dict]:
        nets, err = wifi_list()
        if err:
            self.ear._mark("wifi", False, err)
            return []
        self.ear._mark("wifi", True)
        out = []
        for n in nets:
            if n["signal"] is None:
                continue
            kind, why = classify_wifi(n.get("ssid", ""), n["bssid"])
            if kind in ("hotspot", "hotspot?"):
                out.append({"k": self.key(salt, "wifi", n["bssid"]), "kind": kind, "why": why, "v": int(n["signal"])})
        return out[:30]


def radio_check() -> None:
    """이 PC가 자리 위치 찾기에 쓰는 신호를 들을 수 있는지 확인한다 (이름은 보이지 않고 개수만)."""
    print("이 PC가 블루투스·와이파이 신호를 들을 수 있는지 확인합니다 (약 6초, 기기 이름은 보이지 않습니다)")
    ear = RadioEar()
    wifi_rescan()
    n_ble = len(ear.ble(None, seconds=5.0))
    n_wifi = len(ear.wifi(None))
    print(f"  블루투스   {'들을 수 있음 - 주변 신호 ' + str(n_ble) + '개' if ear.can['ble'] else '들을 수 없음'}")
    print(f"  와이파이   {'들을 수 있음 - 주변 신호 ' + str(n_wifi) + '개' if ear.can['wifi'] else '들을 수 없음'}")
    print("  둘 다 들을 수 없으면 이 자리는 '어느 자리 근처' 비교에서 빠집니다 (시험에는 지장 없음).")


# ====================================================================== 서버와 통신
def post(url: str, payload: dict, timeout: float = 5.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "HufsTestAgent/" + VERSION})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def send_evidence(server: str, agent_id: str, recorder, want, exam_id, student_no, record_off: str) -> None:
    """학생이 [소명 자료 제출]을 눌렀다: 이 시험의 화면 기록을 zip 하나로 묶어 보낸다 (못 보내면 그 까닭을 보낸다)."""
    body = {"agentId": agent_id, "want": want}
    path, frames = (None, 0)
    if record_off:
        body["error"] = record_off
    elif not (exam_id and student_no):
        body["error"] = "어느 시험의 기록인지 알 수 없습니다"
    else:
        path, frames = recorder.bundle(exam_id, student_no)
        if not path:
            body["error"] = "이 PC에 이 시험의 화면 기록이 없습니다"
        elif path.stat().st_size > 100_000_000:
            body["error"] = f"화면 기록 파일이 너무 큽니다 ({path.stat().st_size // 1_000_000}MB, 최대 100MB)"
    if "error" not in body:
        size = path.stat().st_size
        say(f"학생이 [소명 자료 제출]을 눌러 화면 기록을 보냅니다: {path.name} ({max(1, size // 1024):,} KB, 장면 {frames}장)")
        body |= {"filename": path.name, "frames": frames, "dataB64": base64.b64encode(path.read_bytes()).decode("ascii")}
    else:
        say(f"학생이 [소명 자료 제출]을 눌렀지만 화면 기록을 보낼 수 없습니다 - {body['error']}")
    for i in range(3):
        try:
            post(server + "/api/agent/evidence", body, timeout=300)
            if "error" not in body:
                say("화면 기록을 보냈습니다.")
            return
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error", "")
            except Exception:  # noqa: BLE001
                msg = ""
            say(f"화면 기록을 보내지 못했습니다 ({e.code} {msg})")
            return
        except (urllib.error.URLError, OSError, ValueError) as e:
            say(f"화면 기록 보내기 실패 - 다시 시도합니다 ({getattr(e, 'reason', e)})")
            time.sleep(3)


def public_match(m: dict) -> dict:
    return {k: m[k] for k in ("key", "name", "category", "kind", "exe", "count", "how", "title")}


# ====================================================================== 감독 서버 주소 정하기
def server_from_name(name: str) -> str | None:
    """시험 사이트에서 내려받은 exe 의 파일 이름에 적힌 감독 서버 주소.
       HUFS-Test-Agent_192.168.0.5_8780.exe → http://192.168.0.5:8780
       HUFS-Test-Agent_https_exam.example.com_443.exe → https://exam.example.com
       브라우저가 붙이는 ' (1)' 같은 꼬리는 무시한다. 이름에 주소가 없으면 None."""
    m = re.match(r"hufs-test-agent_(https_)?([a-z0-9](?:[a-z0-9.\-]*[a-z0-9])?)_(\d{1,5})(?!\d)", name.strip().lower())
    if not m:
        return None
    scheme, host, port = ("https" if m.group(1) else "http"), m.group(2), int(m.group(3))
    if not 1 <= port <= 65535:
        return None
    return f"{scheme}://{host}" + ("" if port == (443 if scheme == "https" else 80) else f":{port}")


def tidy_server(text: str) -> str:
    """사람이 입력한 주소를 다듬는다. '192.168.0.5:8780' 처럼 http:// 를 빼고 적어도 받는다."""
    s = text.strip().rstrip("/")
    if s and "://" not in s:
        s = "http://" + s
    return s


def pick_server(given: str | None) -> str:
    """--server 로 준 주소 → (exe) 파일 이름에 적힌 주소 → (exe) 직접 입력 → 이 컴퓨터."""
    if given:
        return tidy_server(given)
    if not FROZEN:
        return DEFAULT_SERVER
    named = server_from_name(os.path.basename(sys.executable))
    if named:
        return named
    try:
        typed = input("감독 서버 주소를 입력하세요 (예: 192.168.0.5:8780 / 이 컴퓨터가 감독 서버면 그냥 Enter): ")
    except (EOFError, OSError):
        typed = ""
    return tidy_server(typed) or DEFAULT_SERVER


def open_site(url: str):
    """시험 사이트를 기본 브라우저로 연다.
       exe 로 실행 중이면 그 사이에만 DLL 검색 폴더를 기본값으로 돌려 둔다
       (새로 뜨는 브라우저가 이 프로그램의 임시 폴더에서 DLL 을 찾지 않게)."""
    k32 = None
    if FROZEN and IS_WIN:
        try:
            k32 = ctypes.WinDLL("kernel32")
            k32.SetDllDirectoryW.argtypes = (ctypes.c_wchar_p,)
            k32.SetDllDirectoryW(None)
        except (AttributeError, OSError):
            k32 = None
    try:
        webbrowser.open(url)
    finally:
        if k32 and getattr(sys, "_MEIPASS", None):
            k32.SetDllDirectoryW(sys._MEIPASS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=None,
                    help="감독 서버 주소 (기본: http://localhost:8780. exe 는 파일 이름에 적힌 주소, 없으면 실행할 때 물음)")
    ap.add_argument("--dry-run", action="store_true", help="연습 모드: 검사·보고만 하고 프로그램을 끄지 않음")
    ap.add_argument("--no-browser", action="store_true", help="시작할 때 시험 사이트를 열지 않음")
    ap.add_argument("--scan-only", action="store_true", help="한 번 검사한 결과만 보여 주고 끝냄 (아무것도 끄지 않음)")
    ap.add_argument("--no-record", action="store_true", help="소명용 화면 기록을 끔")
    ap.add_argument("--record-interval", type=float, default=5.0, help="화면을 찍는 간격(초). 기본 5초")
    ap.add_argument("--record-scale", type=float, default=0.6, help="화면 기록 해상도 비율(0.2~1). 기본 0.6")
    ap.add_argument("--record-dir", default=str(Path.home() / "HUFS 시험 소명자료"), help="화면 기록을 저장할 폴더 (이 PC)")
    ap.add_argument("--radio-check", action="store_true",
                    help="이 PC가 자리 위치 찾기용 블루투스·와이파이 신호를 들을 수 있는지만 확인하고 끝냄")
    for out in (sys.stdout, sys.stderr):                      # 글자를 못 찍는 창(cp949 등)에서도 멈추지 않게 (--help 포함)
        try:
            out.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    args = ap.parse_args()
    if FROZEN and IS_WIN:
        try:
            ctypes.windll.kernel32.SetConsoleTitleW("HUFS Test Agent - 시험 도우미 프로그램")
        except (AttributeError, OSError):
            pass
    if args.radio_check:
        radio_check()
        return
    server = pick_server(args.server)
    if not server.startswith(("http://", "https://")):
        sys.exit("감독 서버 주소는 http:// 또는 https:// 로 시작해야 합니다")

    self_exe = os.path.basename(sys.executable).lower()   # exe 로 실행하면 이 창(콘솔)의 주인이 이 파일로 나온다
    agent_id = secrets.token_urlsafe(18)
    code = f"{secrets.randbelow(900000) + 100000}"
    host = socket.gethostname()
    scanner = Scanner(Win()) if IS_WIN else None
    dry = args.dry_run or args.scan_only

    recorder = None
    if not (args.no_record or args.scan_only):
        recorder = Recorder(Path(args.record_dir), args.record_interval, args.record_scale)
    ear = RadioEar() if IS_WIN and not args.scan_only else None   # 서버가 의심 기기 주소를 줄 때만 듣는다
    scout = RadioScout(ear) if ear else None        # 서버가 '학생 PC로 듣기'를 요청할 때만 의심 기기를 찾는다

    print("=" * 60)
    print(" HUFS Test Agent - 시험 도우미 프로그램")
    print(f"   감독 서버   {server}")
    print(f"   연결 코드   {code[:3]} {code[3:]}   (시험 화면이 자동으로 못 찾을 때 입력)")
    print(f"   모드        {'연습 모드 - 아무것도 끄지 않습니다' if dry else '시험 모드'}")
    if recorder and recorder.available:
        print(f"   화면 기록   켜짐 — 시험 중 {args.record_interval:g}초 간격, 이 PC에만 저장 (소명용)")
        print(f"               저장 위치: {args.record_dir}")
        print("               서버로 보내지 않습니다. 소명 요청 시 학생이 직접 제출합니다. 끄려면 --no-record")
    elif recorder and not recorder.available:
        print("   화면 기록   꺼짐 — 켜려면 pip install pillow 후 다시 실행 (지금은 기록 없이 진행)")
    if not IS_WIN:
        print("   ※ 이 운영체제에서는 프로그램 검사를 지원하지 않습니다 (Windows 전용)")
    print("   시험이 끝날 때까지 이 창을 닫지 마세요. 끝내려면 Ctrl+C")
    print("=" * 60, flush=True)

    base = {"agentId": agent_id, "code": code, "host": host, "os": f"{platform.system()} {platform.release()}",
            "supported": bool(scanner), "dryRun": dry, "version": VERSION}
    st = {"rulesVersion": None, "autoKill": False, "student": None, "exam": None, "connected": None, "names": None,
          "evidenceTold": False, "fgLast": "", "fgAt": 0.0, "evSent": None}
    # 화면 기록을 하지 않는 실행이면 [소명 자료 제출]을 눌러도 보낼 것이 없다
    record_off = ("화면 기록을 끈 채로 실행했습니다 (--no-record)" if not recorder
                  else "화면 기록 부품(Pillow)이 없어 이 PC에서는 화면 기록을 하지 않았습니다" if not recorder.available else "")
    killed: list[dict] = []
    opened = args.no_browser or args.scan_only
    try:
        while True:
            t0 = time.time()
            matches = scanner.scan() if scanner else []
            if st["autoKill"] and not dry:
                for m in matches:
                    if m["kind"] == "process":
                        ok = scanner.kill(m)
                        killed.append(public_match(m) | {"auto": True, "ok": ok})
                        m["dead"] = ok
                        say(f"자동 종료: {m['name']} ({m['exe']})" + ("" if ok else " - 실패"))
                matches = [m for m in matches if not m.get("dead")]
            # 시험 중 '앞에 떠 있는 창'이 시험 창이 아니면 감독관에게 알린다 (창 이름·제목만, 키 입력은 아님)
            fg_extra = {}
            if scanner and st["autoKill"]:
                try:
                    fg = scanner.win.foreground()
                except Exception:    # noqa: BLE001
                    fg = None
                # 무시할 것: 이 콘솔·파이썬·시스템 창 (바탕화면 등). 브라우저는 '시험 창'만 빼고 본다.
                other = None
                if fg and fg[0] and fg[0] not in FG_IGNORE and fg[0] != self_exe:
                    is_exam = fg[0] in BROWSERS and "hufs test agent" in (fg[1] or "").lower()
                    if not is_exam:
                        other = fg                            # 다른 브라우저 창(ChatGPT 등)이나 다른 앱
                if other:
                    now = time.time()
                    if other[0] != st["fgLast"] or now - st["fgAt"] > 15:
                        st["fgLast"], st["fgAt"] = other[0], now
                        fg_extra = {"foreground": {"exe": other[0],
                                                   "name": other[0][:-4] if other[0].endswith(".exe") else other[0],
                                                   "title": (other[1] or "")[:90]}}
                        say(f"시험 중 다른 창을 앞에 둠: {fg_extra['foreground']['name']}")
                else:
                    st["fgLast"] = ""
            radio = {}
            if ear:                                            # 의심 기기의 신호 세기 (서버가 주소를 줬을 때만 잰 것)
                radio = {"radioCan": ear.can}
                got = ear.take()
                if got:
                    radio["radio"] = got
            if scout:
                got = scout.take()
                if got:
                    radio["scout"] = got
            try:
                resp = post(server + "/api/agent/report", base | {
                    "rulesVersion": st["rulesVersion"], "matches": [public_match(m) for m in matches],
                    "killed": killed, **fg_extra, **radio})
            except (urllib.error.URLError, OSError, ValueError) as e:
                if st["connected"] is not False:
                    say(f"감독 서버에 연결할 수 없습니다 - 계속 다시 시도합니다 ({getattr(e, 'reason', e)})")
                st["connected"] = False
                time.sleep(2)
                continue
            killed = []
            if st["connected"] is not True:
                say(f"감독 서버 연결됨 - 시험: {resp.get('examTitle', '')}")
                st["connected"] = True
            if "rules" in resp and scanner:
                scanner.set_rules(resp["rules"])
                first = st["rulesVersion"] is None
                st["rulesVersion"] = resp["rulesVersion"]
                say(f"금지 프로그램 목록 받음 ({len(resp['rules'])}개 항목)")
                if first:
                    continue                                   # 목록을 받았으니 바로 한 번 더 검사
            if args.scan_only:
                if not matches:
                    print("\n금지 프로그램이 없습니다.")
                for m in matches:
                    tail = f" · 창 제목 '{m['title']}'" if m["kind"] == "window" else f" · {m['exe']} x{m['count']}"
                    print(f"  - [{m['category']}] {m['name']}{tail} · 근거: {m['how']}")
                return
            if not opened:                                     # 서버와 연결된 뒤에 시험 사이트를 연다
                opened = True
                open_site(f"{server}/?agent={agent_id}")
                say("시험 사이트를 열었습니다. 브라우저에서 입장하세요")
            if ear:
                ear.set_targets(resp.get("radioTargets"))      # 없으면 빈 목록 → 듣지 않음
            if scout:
                scout.set_scan(resp.get("scan"))               # 없으면 의심 기기 찾기를 멈춘다
            if resp.get("student") != st["student"]:
                st["student"] = resp.get("student")
                say(f"시험 화면과 연결됨: {st['student']}" if st["student"] else "시험 화면과 연결이 풀렸습니다")
            names = sorted(m["name"] for m in matches)
            if names != st["names"]:
                st["names"] = names
                say("금지 프로그램 발견: " + ", ".join(names) if names else "금지 프로그램 없음")
            if bool(resp.get("autoKill")) != st["autoKill"]:
                st["autoKill"] = bool(resp.get("autoKill"))
                if st["autoKill"]:
                    say("시험 시작 - 금지 프로그램이 켜지면 " + ("기록만 합니다 (연습 모드)" if dry else "자동으로 종료합니다"))
                else:
                    say("시험 중이 아닙니다 - 자동 종료를 멈춥니다")

            # 소명용 화면 기록 (이 PC에만 저장, 서버로 전송하지 않음)
            if recorder:
                want = (recorder.available and resp.get("examStatus") == "running"
                        and bool(resp.get("student")) and resp.get("examId") and resp.get("studentNo"))
                if want and not recorder.is_running():
                    recorder.start(resp["examId"], resp["studentNo"])
                    say(f"화면 기록 시작 — 이 PC에만 저장됩니다: {recorder.folder}")
                elif recorder.is_running() and not want:
                    zp = recorder.stop()
                    say(f"화면 기록을 마쳤습니다 ({recorder.frames}장). 소명 자료 파일(이 PC): {zp}")

            # 감독관의 소명 요청 알림 (제출은 학생이 시험 사이트에서 직접 — 자동 전송 없음)
            if resp.get("evidenceRequested") and not st["evidenceTold"]:
                st["evidenceTold"] = True
                say("감독관이 소명 자료를 요청했습니다.")
                if recorder and recorder.zip_path:
                    say(f"  화면 기록 파일(이 PC): {recorder.zip_path}")
                elif recorder and recorder.folder:
                    say(f"  화면 기록 폴더(이 PC): {recorder.folder}  (시험이 끝나면 zip으로 묶입니다)")
                say("  시험 사이트에서 [소명 자료 제출]을 누르면 이 프로그램이 이 시험의 화면 기록을 함께 보냅니다. "
                    "누르지 않으면 아무것도 보내지 않습니다.")
            elif not resp.get("evidenceRequested"):
                st["evidenceTold"] = False
            # 학생이 [소명 자료 제출]을 눌렀다 → 화면 기록을 묶어 보낸다 (한 번 누를 때마다 한 번)
            want = resp.get("evidenceUpload")
            if want and want != st["evSent"]:
                st["evSent"] = want
                threading.Thread(target=send_evidence, daemon=True,
                                 args=(server, agent_id, recorder, want, resp.get("examId"), resp.get("studentNo"),
                                       record_off)).start()

            acted = False
            for c in resp.get("commands") or []:               # 학생이 시험 화면에서 [종료]를 누름
                if c.get("action") != "kill":
                    continue
                for m in matches:
                    if m["kind"] == "process" and c.get("key") in ("*", m["key"]):
                        ok = False if dry else scanner.kill(m)
                        killed.append(public_match(m) | {"auto": False, "ok": ok, "dry": dry})
                        say(f"종료: {m['name']} ({m['exe']})" + (" - 연습 모드라 끄지 않음" if dry else "" if ok else " - 실패"))
                        acted = True
            if acted:
                time.sleep(0.4)                                # 꺼질 시간을 조금 주고 바로 다시 검사·보고
                continue
            time.sleep(max(0.2, float(resp.get("interval") or 1.5) - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            post(server + "/api/agent/report", base | {"bye": True}, timeout=2)
        except (urllib.error.URLError, OSError, ValueError):
            pass
        if recorder and (recorder.is_running() or (recorder.folder and not recorder.zip_path)):
            zp = recorder.stop()
            if zp:
                say(f"화면 기록을 저장했습니다 (이 PC): {zp}")
        say("도우미 프로그램을 끝냅니다")


def hold_window():
    """exe 를 더블클릭해 실행했을 때, 오류가 나면 창이 바로 닫혀 안내를 읽을 수 없다 → Enter 를 누를 때까지 기다린다."""
    try:
        if FROZEN and sys.stdin and sys.stdin.isatty():
            input("\nEnter 키를 누르면 창이 닫힙니다.")
    except (EOFError, OSError, ValueError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code not in (0, None):
            if isinstance(e.code, str):                        # sys.exit("안내") — 창이 닫히기 전에 보여 준다
                print(e.code, file=sys.stderr, flush=True)
                e.code = 1
            hold_window()
        raise
    except Exception:                                          # noqa: BLE001
        import traceback
        traceback.print_exc()
        hold_window()
        sys.exit(1)
