"""HUFS-Test-Agent.exe 만들기 — 도우미 프로그램(hufs_test_agent.py)을 Python 없이 실행되는 파일 하나로 묶는다.

이 파일을 직접 실행하지 말고 프로젝트 폴더의 build_agent_exe.bat 을 실행하세요.
(빌드용 가상 환경 .venv-build 를 만들고 PyInstaller·Pillow 를 설치한 뒤 이 파일을 돌립니다)

결과: agent/HUFS-Test-Agent.exe
  - 감독 서버가 시험 사이트의 [프로그램 내려받기]로 이 파일을 내려 줍니다 (없으면 hufs_test_agent.py 를 내려 줍니다).
  - 도우미 프로그램(hufs_test_agent.py)을 고친 뒤에는 다시 만들어야 exe 에도 반영됩니다.
  - 파일 아이콘은 brand/logo.ico (새 로고). 그 파일이 없으면 PyInstaller 기본 아이콘으로 만듭니다.
  - 자리 위치 찾기의 블루투스 세기 재기에 쓰는 bleak(+ Windows 블루투스 부품 winrt)를 함께 넣습니다.
    빌드 환경에 bleak 가 없으면 빼고 만듭니다 (그 exe 는 와이파이 세기만 잽니다).
"""
from __future__ import annotations

import hashlib
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = HERE / "hufs_test_agent.py"
WORK = ROOT / ".venv-build" / "pyinstaller"
NAME = "HUFS-Test-Agent"
ICON = ROOT / "brand" / "logo.ico"     # 16~256px 크기별로 따로 그린 로고 (brand/README.txt)

# 화면 기록(ImageGrab → JPEG)에 쓰지 않는 Pillow 부속과 안 쓰는 큰 모듈은 뺀다 (파일 크기)
EXCLUDES = ["PIL._avif", "PIL._webp", "PIL._imagingcms", "PIL._imagingft", "PIL._imagingtk",
            "PIL.ImageTk", "PIL.ImageQt", "tkinter", "_tkinter", "numpy"]


def version_file(ver: str) -> Path:
    """Windows 파일 속성(자세히)에 보이는 이름·버전."""
    nums = tuple(int(x) for x in (ver.split(".") + ["0"] * 4)[:4])
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041204B0', [
      StringStruct('CompanyName', 'HUFS Test Agent (경진대회 출품작, 프로토타입)'),
      StringStruct('FileDescription', 'HUFS Test Agent 시험 도우미 프로그램'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{NAME}'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('ProductName', 'HUFS Test Agent'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [0x0412, 1200])])
  ]
)
"""
    WORK.mkdir(parents=True, exist_ok=True)
    p = WORK / "version_info.txt"
    p.write_text(text, encoding="utf-8")
    return p


def main() -> int:
    if sys.platform != "win32":
        print("Windows 에서만 만들 수 있습니다.")
        return 1
    try:
        import PIL                      # noqa: F401  exe 안에 넣어야 화면 기록이 된다
        import PyInstaller.__main__ as pyi
    except ImportError as e:
        print(f"빌드에 필요한 것이 없습니다 ({e.name}). build_agent_exe.bat 으로 실행하세요.")
        return 1
    m = re.search(r'^VERSION\s*=\s*"([0-9.]+)"', SRC.read_text(encoding="utf-8"), re.M)
    ver = m.group(1) if m else "0.0.0"
    args = [str(SRC), "--onefile", "--console", "--name", NAME, "--noconfirm", "--clean", "--noupx",
            "--distpath", str(WORK / "dist"), "--workpath", str(WORK / "work"), "--specpath", str(WORK),
            "--version-file", str(version_file(ver)),
            "--hidden-import", "PIL.ImageGrab", "--hidden-import", "PIL.JpegImagePlugin"]
    if ICON.is_file():
        args += ["--icon", str(ICON)]
    else:
        print(f"아이콘 파일이 없어 기본 아이콘으로 만듭니다: {ICON}")
    try:
        import bleak                    # noqa: F401  자리 위치 찾기 — 블루투스 신호 세기
        args += ["--collect-submodules", "bleak", "--collect-submodules", "winrt"]
    except ImportError:
        print("bleak 가 없어 블루투스 세기 재기 없이 만듭니다 (build_agent_exe.bat 으로 실행하면 설치됩니다).")
    for x in EXCLUDES:
        args += ["--exclude-module", x]
    pyi.run(args)
    built = WORK / "dist" / f"{NAME}.exe"
    if not built.is_file():
        print("exe 가 만들어지지 않았습니다.")
        return 1
    out = HERE / f"{NAME}.exe"
    shutil.copy2(built, out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"\n만들었습니다: {out}")
    print(f"  버전 {ver} · {out.stat().st_size:,} bytes · SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
