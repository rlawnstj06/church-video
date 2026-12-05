"""맥 안에서만 열리는 사이트 (http://localhost:8765)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from app import claude_cli, pipeline
from app.analyze import PART_INFO

BASE = pipeline.BASE
APP_DIR = Path(__file__).resolve().parent.parent   # 프로그램 폴더 (화면 파일·글꼴)
RESULTS = BASE / "결과"
app = FastAPI()


@app.middleware("http")
async def only_this_site(request, call_next):
    # 다른 인터넷 사이트가 몰래 이 프로그램에 명령을 보내지 못하게 막음
    if request.method == "POST" and request.headers.get("x-church-app") != "1":
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    return await call_next(request)


def _osascript(script: str) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip() if r.returncode == 0 else ""


def _in_results(p: Path) -> Path:
    p = p.resolve()
    if RESULTS.resolve() not in p.parents and p != RESULTS.resolve():
        raise HTTPException(403)
    return p


@app.get("/", response_class=HTMLResponse)
def index():
    return (APP_DIR / "static" / "index.html").read_text("utf-8")


@app.get("/fonts/{name}")
def font(name: str):
    f = APP_DIR / "assets" / "fonts" / Path(name).name
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


def _version() -> str:
    """지금 켜진 프로그램 버전 (깃허브에 올린 번호 앞 7자리와 날짜). 아빠 맥에 새 버전이 들어갔는지 확인용."""
    try:
        r = subprocess.run(["git", "-C", str(APP_DIR), "log", "-1", "--format=%h %ci"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        h, d, t = r.stdout.split()[:3]
        return f"{h} ({int(d[5:7])}월 {int(d[8:10])}일 {t[:5]})"
    except Exception:  # noqa: BLE001
        return ""


VERSION = _version()


@app.get("/api/info")
def info():
    s = pipeline.load_settings()
    has_results = RESULTS.exists() and any((x / "result.json").exists() for x in RESULTS.iterdir())
    return {"parts": [{"key": k, "label": v[0]} for k, v in PART_INFO.items()],
            "settings": s,
            "has_logo": (BASE / "assets" / "logo.png").exists(),
            "has_youtube_secret": (BASE / "client_secret.json").exists(),
            "has_google_client": (BASE / "client_secret.json").exists() or (BASE / "app" / "google_client.json").exists(),
            "youtube_connected": (BASE / "youtube_token.json").exists(),
            "youtube_status": YT_STATUS,
            "version": VERSION,
            "claude_installed": bool(claude_cli.find_claude()),
            "claude_ok": bool(s.get("claude_ok")),
            "church_done": bool(s["church_name"].strip() and s["pastor_name"].strip()) and s["church_name"] != "OO교회" and s["pastor_name"] != "홍길동 목사",
            "has_results": has_results,
            "fcp_installed": bool(pipeline.find_fcp()[0]),
            "opts": pipeline.auto_opts(), "watch_dir": str(pipeline.WATCH_DIR)}


YT_STATUS = {"state": "", "message": ""}   # 유튜브 연결 진행 상황 (처음 설정 화면이 읽음)


@app.post("/api/open-watch")
def open_watch():
    pipeline.WATCH_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", str(pipeline.WATCH_DIR)])
    return {"ok": True}


@app.post("/api/settings")
def settings(data: dict = Body(...)):
    pipeline.save_settings(data)
    return {"ok": True}


@app.post("/api/pick-video")
def pick_video():
    p = _osascript('POSIX path of (choose file with prompt "예배 풀영상을 선택하세요" of type {"public.movie"})')
    return {"path": p, "name": Path(p).name if p else ""}


@app.post("/api/pick-logo")
def pick_logo():
    p = _osascript('POSIX path of (choose file with prompt "교회 로고(PNG)를 선택하세요" of type {"public.png", "public.image"})')
    if not p:
        return {"ok": False}
    from PIL import Image
    (BASE / "assets").mkdir(exist_ok=True)
    Image.open(p).convert("RGBA").save(BASE / "assets" / "logo.png")
    return {"ok": True}


@app.get("/api/logo")
def logo():
    f = BASE / "assets" / "logo.png"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


@app.post("/api/pick-secret")
def pick_secret():
    p = _osascript('POSIX path of (choose file with prompt "구글에서 받은 client_secret JSON 파일을 선택하세요" of type {"public.json"})')
    if not p:
        return {"ok": False}
    shutil.copy(p, BASE / "client_secret.json")
    return {"ok": True}


@app.post("/api/youtube-connect")
def youtube_connect():
    from app import youtube
    if YT_STATUS["state"] == "waiting" and youtube.reopen():   # 창을 닫았으면 새로 띄우기
        return {"ok": True}
    YT_STATUS.update(state="waiting", message="브라우저에서 교회 유튜브 계정을 고르고 허용해 주세요. "
                     "'확인하지 않은 앱' 화면이 나오면 [고급] → [교회 예배 영상(으)로 이동]을 누르세요.")

    def go():
        try:
            from app import youtube
            name = youtube.connect(BASE)
            pipeline.save_settings({"youtube_channel": name})
            YT_STATUS.update(state="ok", message=f"유튜브 연결됨: {name}")
            pipeline.log(f"유튜브 연결됨: {name}")
        except BaseException as e:  # noqa: BLE001
            YT_STATUS.update(state="error", message=f"연결 실패: {e}")
            pipeline.log(f"유튜브 연결 실패: {e}")
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True}


@app.post("/api/youtube-disconnect")
def youtube_disconnect():
    from app import youtube
    youtube.disconnect(BASE)
    pipeline.save_settings({"youtube_channel": ""})
    YT_STATUS.update(state="", message="")
    return {"ok": True}


@app.get("/api/claude-check")
def claude_check():
    r = claude_cli.check(BASE)
    if r.get("ok") != pipeline.load_settings().get("claude_ok"):
        pipeline.save_settings({"claude_ok": bool(r.get("ok"))})
    return r


@app.post("/api/claude-login")
def claude_login():
    claude_cli.open_login_terminal()
    return {"ok": True}


@app.post("/api/start")
def start(opts: dict = Body(...)):
    if not opts.get("video"):
        raise HTTPException(400, "영상을 먼저 골라 주세요.")
    if not pipeline.start(opts):
        raise HTTPException(409, "이미 작업 중이에요.")
    return {"ok": True}


@app.get("/api/status")
def status():
    return pipeline.STATE


@app.post("/api/choose")
def choose(data: dict = Body(...)):
    """작업 중 썸네일 사진 고르기: {순서 이름: 후보 번호}"""
    if not pipeline.choose(data.get("chosen") or {}):
        raise HTTPException(409, "지금은 고를 썸네일이 없어요.")
    return {"ok": True}


THUMB_JOBS = {}   # 결과 화면의 '썸네일 바꾸기' 후보 찾기 진행 상황


@app.post("/api/thumb-candidates")
def thumb_candidates(data: dict = Body(...)):
    out = _in_results(Path(data["dir"]))
    job = f"{out}|{data['key']}"
    if THUMB_JOBS.get(job, {}).get("state") == "running":
        return {"job": job}
    THUMB_JOBS[job] = {"state": "running"}

    def go():
        try:
            THUMB_JOBS[job] = {"state": "done", "cands": pipeline.thumb_candidates(out, data["key"])}
        except Exception as e:  # noqa: BLE001
            THUMB_JOBS[job] = {"state": "error", "message": str(e)}
    threading.Thread(target=go, daemon=True).start()
    return {"job": job}


@app.get("/api/thumb-candidates")
def thumb_candidates_status(job: str):
    return THUMB_JOBS.get(job, {"state": "none"})


@app.post("/api/thumb-set")
def thumb_set(data: dict = Body(...)):
    out = _in_results(Path(data["dir"]))
    return pipeline.rethumb(out, data["key"], float(data["t"]))


def _trash(paths):
    """파일·폴더를 맥 휴지통으로 보냄(휴지통에서 되살릴 수 있음). 맥이 아니면 '지운 결과' 폴더로."""
    paths = [p for p in paths if p.exists()]
    if not paths:
        return
    if sys.platform == "darwin":
        q = lambda p: '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'
        script = "tell application \"Finder\" to delete {" + ", ".join(f"(POSIX file {q(p)} as alias)" for p in paths) + "}"
        try:
            subprocess.run(["osascript", "-e", script], capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            pass
    for p in [p for p in paths if p.exists()]:   # Finder가 안 됐으면 직접 옮김
        for trash in ([Path.home() / ".Trash"] if sys.platform == "darwin" else []) + [BASE / "지운 결과"]:
            try:
                trash.mkdir(exist_ok=True)
                dst, n = trash / p.name, 2
                while dst.exists():
                    dst, n = trash / f"{p.stem} ({n}){p.suffix}", n + 1
                shutil.move(str(p), str(dst))
                break
            except OSError:
                continue
        if p.exists():
            raise HTTPException(500, "지우지 못했어요. [폴더 열기]로 연 뒤 휴지통으로 끌어다 놓아 주세요.")


def _result_dir(path) -> Path:
    d = _in_results(Path(path))
    if d.parent != RESULTS.resolve() or not d.is_dir():
        raise HTTPException(400, "지울 수 없는 폴더예요.")
    st = pipeline.STATE
    if st.get("running") and st.get("result_dir") and Path(st["result_dir"]).resolve() == d:
        raise HTTPException(409, "지금 만들고 있는 영상이라 끝난 뒤에 지워 주세요.")
    return d


@app.post("/api/delete-result")
def delete_result(data: dict = Body(...)):
    """그날 만든 영상 전부를 폴더째 휴지통으로. dirs 로 여러 날을 한 번에 지울 수도 있음."""
    dirs = [_result_dir(x) for x in (data.get("dirs") or [data["dir"]])]
    _trash(dirs)
    return {"ok": True, "count": len(dirs)}


@app.post("/api/delete-item")
def delete_item(data: dict = Body(...)):
    """영상 하나만 지움(영상·자막·썸네일). 마지막 하나였으면 폴더째 지움."""
    d = _result_dir(data["dir"])
    mf = d / "result.json"
    m = json.loads(mf.read_text("utf-8"))
    it = next((x for x in m["items"] if x["key"] == data["key"]), None)
    if not it:
        raise HTTPException(404, "이미 지워진 영상이에요.")
    rest = [x for x in m["items"] if x is not it]
    if not rest:
        _trash([d])
        return {"ok": True, "folder": True}
    k = it["key"]
    files = {d / f"{k}.mp4", d / f"{k}.srt", d / f"썸네일_{k}.jpg"}
    for f in (it.get("file"), it.get("thumb"), it.get("preview")):
        if f and Path(f).resolve().parent == d:
            files.add(Path(f).resolve())
    _trash(sorted(files))
    m["items"] = rest
    mf.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")
    return {"ok": True, "folder": False}


@app.get("/api/results")
def results():
    out = []
    if RESULTS.exists():
        for d in sorted(RESULTS.iterdir(), reverse=True):
            mf = d / "result.json"
            if mf.exists():
                m = json.loads(mf.read_text("utf-8"))
                m["dir"] = str(d)
                m["name"] = d.name
                out.append(m)
    return out


@app.get("/api/file")
def file(path: str):
    return FileResponse(_in_results(Path(path)))


@app.post("/api/open")
def open_path(data: dict = Body(...)):
    p = _in_results(Path(data["path"]))
    if data.get("app") == "fcp":
        if p.suffix == ".fcpxml":
            from app import fcpxml
            for f in p.parent.glob("*.fcpxml"):   # 예전 버전으로 만든 파일이면 고쳐서 열기
                fcpxml.fix_file(f, pipeline.FCP_LIBRARY)
        pipeline.open_in_fcp(p)
    elif data.get("reveal"):
        subprocess.run(["open", "-R", str(p)])
    else:
        subprocess.run(["open", str(p)])
    return {"ok": True}


@app.post("/api/pick-export")
def pick_export(data: dict = Body(...)):
    """파이널컷에서 내보낸 영상 고르기 (모두 올리기에서 순서마다 하나씩)."""
    key = str(data.get("key", ""))[:80].replace('"', "'")
    p = _osascript(f'POSIX path of (choose file with prompt "파이널컷에서 내보낸 [{key}] 영상을 고르세요" of type {{"public.movie"}})')
    return {"path": p or ""}


@app.post("/api/upload")
def upload(data: dict = Body(...)):
    """data: {dir, keys: [...], pick: bool} — pick이면 파이널컷에서 내보낸 파일을 고르게 함."""
    out = _in_results(Path(data["dir"]))
    files = {}
    if data.get("pick"):
        key = data["keys"][0]
        p = _osascript(f'POSIX path of (choose file with prompt "파이널컷에서 내보낸 [{key}] 영상을 고르세요" of type {{"public.movie"}})')
        if not p:
            return {"ok": False}
        files[key] = p
    for key, p in (data.get("files") or {}).items():   # 사이트에서 하나씩 고른 내보낸 파일
        if key in data["keys"] and Path(p).is_file():
            files[key] = p
    if not pipeline.upload_async(out, data["keys"], files):
        raise HTTPException(409, "이미 작업 중이에요.")
    return {"ok": True}


def _keep_awake():
    """작업하는 동안만 맥이 잠들지 않게 합니다."""
    import time
    p = None
    while True:
        busy = bool(pipeline.STATE.get("running"))
        if busy and p is None and sys.platform == "darwin":
            p = subprocess.Popen(["caffeinate", "-i"])
        elif not busy and p is not None:
            p.terminate()
            p = None
        time.sleep(5)


def _auto_update():
    """새 버전이 올라오면, 작업 중이 아닐 때 스스로 꺼짐 → 맥이 바로 다시 켜면서(run.sh) 새 버전을 받음.
    맥 자동 실행(LaunchAgent)으로 켜졌을 때만."""
    import time
    if not os.environ.get("CHURCH_NO_BROWSER") or not (APP_DIR / ".git").exists():
        return
    git = lambda *a: subprocess.run(["git", "-C", str(APP_DIR), *a], capture_output=True, text=True, timeout=60)
    time.sleep(60)
    while True:
        try:
            if git("fetch", "-q", "origin").returncode == 0:
                head, new = git("rev-parse", "HEAD").stdout.strip(), git("rev-parse", "origin/main").stdout.strip()
                if head and new and head != new:
                    while pipeline.STATE.get("running"):
                        time.sleep(30)
                    print("새 버전이 있어 다시 켭니다.", flush=True)
                    os._exit(0)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(600)


def main():
    pipeline.start_watch()
    threading.Thread(target=_keep_awake, daemon=True).start()
    threading.Thread(target=_auto_update, daemon=True).start()
    if not os.environ.get("CHURCH_NO_BROWSER"):
        threading.Timer(1.2, lambda: webbrowser.open("http://localhost:8765")).start()
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")


if __name__ == "__main__":
    main()
