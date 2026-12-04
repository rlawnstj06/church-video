"""아빠 맥에 로그인된 Claude(Claude Code)를 불러서 쓰는 부분.

API 키 없이, 'claude' 프로그램에 로그인한 Claude 구독으로 실행됩니다.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

EXTRA_PATHS = [str(Path.home() / ".local/bin"), str(Path.home() / ".claude/local"),
               "/opt/homebrew/bin", "/usr/local/bin"]


def find_claude() -> str | None:
    path = os.pathsep.join([os.environ.get("PATH", "")] + EXTRA_PATHS)
    return shutil.which("claude", path=path)


def _run(prompt: str, stdin_text: str, model: str, cwd: Path, timeout: int) -> dict:
    exe = find_claude()
    if not exe:
        raise RuntimeError("Claude 프로그램이 설치되어 있지 않아요. 설정 화면에서 'Claude 연결'을 눌러 주세요.")
    cmd = [exe, "-p", prompt, "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    r = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=str(cwd), timeout=timeout)
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        msg = (r.stderr or r.stdout).strip()[-400:]
        if "login" in msg.lower() or "auth" in msg.lower():
            raise RuntimeError("Claude에 로그인이 안 되어 있어요. 설정 화면에서 'Claude 로그인'을 눌러 주세요.")
        raise RuntimeError(f"Claude 실행 오류: {msg}")
    if data.get("is_error"):
        res = str(data.get("result", ""))
        if "login" in res.lower() or "auth" in res.lower():
            raise RuntimeError("Claude에 로그인이 안 되어 있어요. 설정 화면에서 'Claude 로그인'을 눌러 주세요.")
        if "limit" in res.lower():
            raise RuntimeError("Claude 사용 한도에 걸렸어요. 몇 시간 뒤에 다시 시도해 주세요.")
        raise RuntimeError(f"Claude 오류: {res[:300]}")
    return data


def _extract_json(text: str) -> dict:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("JSON 없음")
    return json.loads(text[a:b + 1])


def ask_json(prompt: str, stdin_text: str, model: str, cwd: Path, timeout: int = 1200) -> dict:
    """Claude에게 묻고 JSON 답을 받습니다. 형식이 깨지면 한 번 더 시도합니다."""
    last = None
    for _ in range(2):
        data = _run(prompt, stdin_text, model, cwd, timeout)
        try:
            return _extract_json(str(data.get("result", "")))
        except (ValueError, json.JSONDecodeError) as e:
            last = e
            prompt += "\n\n(중요: 설명 없이 JSON 하나만 출력하세요.)"
    raise RuntimeError(f"Claude 답을 읽지 못했어요: {last}")


def check(cwd: Path) -> dict:
    """설정 화면의 '연결 확인' 버튼."""
    if not find_claude():
        return {"ok": False, "message": "Claude 프로그램이 설치되어 있지 않아요."}
    try:
        _run("'연결됨'이라고만 답하세요.", "", "", cwd, 120)
        return {"ok": True, "message": "Claude 연결됨"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


def open_login_terminal():
    """터미널을 열어 claude를 실행 → 처음이면 로그인 화면이 나옵니다."""
    exe = find_claude() or "claude"
    script = f'tell application "Terminal"\n activate\n do script "{exe}"\nend tell'
    subprocess.run(["osascript", "-e", script])
