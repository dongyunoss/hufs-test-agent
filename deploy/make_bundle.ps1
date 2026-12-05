# HUFS Test Agent - 클라우드 서버에 올릴 묶음(hufs-test-agent-cloud.tar.gz)을 만든다.
#   powershell -ExecutionPolicy Bypass -File deploy\make_bundle.ps1
# 들어가는 것: 감독 서버(server/app.py, signals.py), 웹 화면(web), 도우미 프로그램(agent: .py 와, 있으면 exe), 시험 설정(data/*.json), 설치 스크립트
# 빼는 것:     시험 기록(data/records), 가상 환경, 복원 지점, 교실 노트북용 station.py
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot "hufs-test-agent-cloud.tar.gz"
$stage = Join-Path ([IO.Path]::GetTempPath()) ("hufs-bundle-" + [Guid]::NewGuid().ToString("N"))
$dst = Join-Path $stage "hufs-test-agent"

New-Item -ItemType Directory -Force "$dst\server", "$dst\agent", "$dst\data", "$dst\deploy" | Out-Null
Copy-Item "$root\server\app.py", "$root\server\signals.py" "$dst\server"
Copy-Item "$root\web" "$dst\web" -Recurse
Copy-Item "$root\agent\hufs_test_agent.py" "$dst\agent"
# 도우미 프로그램 exe (build_agent_exe.bat 으로 만든 것). 있으면 함께 올려 [프로그램 내려받기]가 exe 를 내려 주게 한다.
$exe = "$root\agent\HUFS-Test-Agent.exe"
if (Test-Path $exe) {
    if ((Get-Item $exe).LastWriteTime -lt (Get-Item "$root\agent\hufs_test_agent.py").LastWriteTime) {
        Write-Warning "HUFS-Test-Agent.exe 가 hufs_test_agent.py 보다 오래됐습니다. build_agent_exe.bat 으로 다시 만든 뒤 묶으세요."
    }
    Copy-Item $exe "$dst\agent"
} else {
    Write-Warning "agent\HUFS-Test-Agent.exe 가 없습니다. 학생에게는 .py 만 내려 줍니다 (exe 를 넣으려면 build_agent_exe.bat 을 먼저 실행)."
}
Copy-Item "$root\data\exam.json", "$root\data\forbidden.json" "$dst\data"

# 설치 스크립트는 리눅스에서 돌므로 줄 끝을 LF 로 맞춘다 (CRLF 면 bash 가 실행하지 못한다)
$sh = [IO.File]::ReadAllText("$root\deploy\install.sh") -replace "`r`n", "`n"
[IO.File]::WriteAllText("$dst\deploy\install.sh", $sh, (New-Object Text.UTF8Encoding($false)))

if (Test-Path $out) { Remove-Item $out -Force }
& "$env:SystemRoot\System32\tar.exe" -czf $out -C $stage hufs-test-agent      # Windows 에 들어 있는 tar (Git Bash 의 tar 는 C:\ 경로를 못 읽는다)
if ($LASTEXITCODE -ne 0) { throw "tar failed ($LASTEXITCODE)" }
Remove-Item $stage -Recurse -Force
"{0}  ({1:N0} bytes)" -f $out, (Get-Item $out).Length
