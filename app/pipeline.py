"""사이트에서 '시작'을 누르면 도는 전체 작업."""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from app import analyze, cuts, fcpxml, fonts, render, thumbnail, transcribe
from app.analyze import PART_INFO

BASE = Path(__file__).resolve().parent.parent
SETTINGS_FILE = BASE / "settings.json"

# 영상 제목·파일 이름 모양 (설정에서 바꿀 수 있음). 한 줄에 '순서 = 모양'
# {날짜}=20261122  {예배}=주일  {예배이름}=주일예배  {본문}=누가복음 4:14-30  {설교제목}  {이름}  {순서}
TITLE_FORMATS_DEFAULT = """찬양 = {날짜} {예배} 찬양
기도 = {날짜} {예배} 대표기도
말씀암송 = {날짜} 성경암송
설교 = {본문} {설교제목}
전체예배 = {날짜} {예배이름} 전체
그밖 = {날짜} {예배} {순서}"""

DEFAULT_SETTINGS = {
    "church_name": "",
    "service_name": "주일예배",
    "pastor_name": "",
    "praise_team": "찬양팀",
    "logo_position": "top-left",
    "logo_width_ratio": 0.13,
    "face_zoom": 1.15,   # 찬양·특송 말고는 얼굴 쪽으로 이만큼 확대 (1이면 확대 안 함)
    "logo_opacity": 0.85,
    "whisper_model": "mlx-community/whisper-large-v3-turbo",
    "claude_model": "opus",
    "youtube_category_id": "29",
    "youtube_tags": "교회, 예배, 주일예배",
    "playlists": {"찬양": "", "기도": "", "말씀암송": "", "설교": "", "광고": "", "특송": "", "축도": "",
                  "쇼츠": "", "전체예배": ""},
    "description_footer": "",
    "title_formats": TITLE_FORMATS_DEFAULT,
    "word_fixes": "",          # 자막에서 자주 틀리는 말: 한 줄에 '틀린말 = 바른말'
    "watch_folder": True,      # 바탕화면 '예배영상 넣는곳' 폴더에 영상을 넣으면 자동 시작
    "claude_ok": False,        # [연결 확인]에 성공한 적이 있는지 (처음 설정 안내용)
    "youtube_channel": "",     # 로그인한 유튜브 채널 이름 (확인용)
    "default_opts": {},        # 사이트에서 '기본으로 저장'한 체크 항목
}

# 아무것도 안 바꾸면 이대로 '전부 자동'으로 합니다.
DEFAULT_OPTS = {
    "parts": ["찬양", "기도", "말씀암송", "설교"], "output": "fcp",
    "subtitles": True, "subtitles_praise": False, "fix_typos": True, "name_cards": True,
    "cut_silence": False, "cut_ai": True, "cut_sermon": False, "style_fx": True, "loudnorm": True, "audio_clean": True, "logo": True, "thumbnails": True,
    "shorts": True, "shorts_count": 2, "full_service": False, "youtube": True, "privacy": "private",
}
WATCH_DIR = Path.home() / "Desktop" / "예배영상 넣는곳"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts"}

STATE = {"running": False, "step": "", "progress": 0.0, "log": [], "error": "", "result_dir": "", "choose": None}
_lock = threading.Lock()


def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    if SETTINGS_FILE.exists():
        saved = json.loads(SETTINGS_FILE.read_text("utf-8"))
        s.update({k: v for k, v in saved.items() if k != "playlists"})
        s["playlists"].update(saved.get("playlists", {}))
    return s


def save_settings(new: dict):
    s = load_settings()
    s.update({k: v for k, v in new.items() if k in DEFAULT_SETTINGS and k != "playlists"})
    if isinstance(new.get("playlists"), dict):
        s["playlists"].update(new["playlists"])
    SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), "utf-8")


def log(msg: str):
    STATE["log"].append(f"{time.strftime('%H:%M:%S')}  {msg}")
    STATE["log"] = STATE["log"][-300:]


def step(name: str, progress: float):
    STATE["step"], STATE["progress"] = name, progress
    log(f"▶ {name}")


# ───────── 제목/설명 ─────────

def label(t: str) -> str:
    return PART_INFO[t][0]


def person_for(p, info, s):
    t = p["type"]
    if t in ("설교", "축도"):
        return s["pastor_name"]
    if t == "찬양":
        return s["praise_team"]
    if t == "기도":
        return info.get("prayer_person") or p.get("person", "")
    if t == "말씀암송":
        return info.get("recite_person") or p.get("person", "")
    return p.get("person", "")


def _formats(s) -> dict:
    out = {}
    for line in (TITLE_FORMATS_DEFAULT + "\n" + (s.get("title_formats") or "")).splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def title_for(p, plan, info, s):
    """설정의 '영상 제목 모양'대로 제목을 만듦. 예: 20261122 주일 대표기도"""
    t = p["type"]
    name = label(t) if t in PART_INFO else t
    fm = _formats(s)
    f = fm.get(t) or fm.get(name) or fm.get("그밖", "{날짜} {예배} {순서}")
    svc = s.get("service_name", "")
    vals = {"날짜": re.sub(r"\D", "", info.get("date", "")),
            "예배": svc.removesuffix("예배").strip() or svc, "예배이름": svc,
            "본문": plan.get("scripture", ""), "설교제목": plan.get("sermon_title", ""),
            "이름": person_for(p, info, s) if t in PART_INFO else "", "순서": name}
    if t == "설교" and not (vals["본문"] or vals["설교제목"]):
        f = "{날짜} {예배} 설교"
    title = re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), ""), f)
    title = re.sub(r"\s+", " ", title).strip(" |·-")
    return title[:100] or f"{vals['날짜']} {name}"


def two_lines(text: str) -> str:
    """썸네일 큰 글씨용: 쉼표나 가운데 띄어쓰기에서 두 줄로."""
    text = text.strip()
    if "," in text:
        a, b = text.split(",", 1)
        return f"{a.strip()},\n{b.strip()}"
    if len(text) > 10 and " " in text:
        sp = [i for i, c in enumerate(text) if c == " "]
        i = min(sp, key=lambda k: abs(k - len(text) / 2))
        return f"{text[:i]}\n{text[i + 1:]}"
    return text


def file_name(title: str, used: set) -> str:
    """제목을 파일 이름으로 (맥·윈도우에서 못 쓰는 글자만 바꿈). 겹치면 뒤에 숫자."""
    n = re.sub(r'[\\/*?"<>|]', "-", title.replace(":", ".")).strip(" .")[:80] or "영상"
    base, i = n, 2
    while n in used:
        n, i = f"{base} ({i})", i + 1
    used.add(n)
    return n


def hashtags(s, *more) -> str:
    tags = [s["church_name"], s["service_name"], *more]
    return " ".join("#" + re.sub(r"\s+", "", t) for t in dict.fromkeys(t for t in tags if t and t.strip()))


def description_for(p, plan, info, s):
    """유튜브 설명. 참고한 교회 채널들처럼 맨 위에 핵심 정보를 한눈에, 그다음 요약, 교회 안내, 해시태그."""
    t, who = p["type"], person_for(p, info, s)
    head = f"✨ {s['church_name']} {info['date']} {s['service_name']}".replace("  ", " ")
    if t == "설교":
        lines = [head, ""]
        if plan.get("sermon_title"):
            lines.append(f"✝️ 제목 : {plan['sermon_title']}")
        if plan.get("scripture"):
            lines.append(f"📖 본문 : {plan['scripture']}")
        if s["pastor_name"]:
            lines.append(f"🎙️ 설교 : {s['pastor_name']}")
        if plan.get("sermon_summary"):
            lines += ["", "📝 설교 요약", plan["sermon_summary"]]
        elif p.get("summary"):
            lines += ["", p["summary"]]
        tags = hashtags(s, "설교", "주일설교")
    else:
        lines = [f"{head} · {label(t)}", ""]
        if who:
            lines.append(f"🙏 {label(t)} : {who}" if t != "찬양" else f"🎵 찬양 : {who}")
        if p.get("summary"):
            lines += ["", p["summary"]]
        tags = hashtags(s, label(t))
    if s.get("description_footer", "").strip():
        lines += ["", "⛪ 교회 안내", s["description_footer"].strip()]
    lines += ["", tags]
    return "\n".join(lines)


def name_card(p, plan, info, s):
    """각 영상 처음에 왼쪽 아래 나오는 이름 자막 (큰 글씨, 작은 글씨)."""
    t, who = p["type"], person_for(p, info, s)
    if t == "설교":
        title = plan.get("sermon_title") or "설교"
        return title, " · ".join(b for b in [plan.get("scripture", ""), who] if b)
    if t == "광고":
        return "교회 소식", ""
    return label(t), who


def _clock(t: float, long: bool) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if long else f"{t // 60}:{t % 60:02d}"


def chapters_text(plan, duration) -> str:
    """유튜브 챕터(설명란 시간표). 0:00부터 시작, 3개 이상, 10초 이상 간격이어야 유튜브가 인식함."""
    marks = [(0.0, "예배 시작")]
    for c in plan.get("chapters", []):
        st = max(0.0, c["start"])
        name = label(c["type"])
        if st < 10:
            marks[0] = (0.0, name)
        elif st - marks[-1][0] >= 10:
            marks.append((st, name))
    if len(marks) < 3:
        return ""
    long = duration >= 3600
    return "\n".join(f"{_clock(t, long)} {n}" for t, n in marks)


def write_share(out: Path, manifest: dict):
    """교회 단체방에 붙여 넣을 공유 문구 (유튜브 주소가 생기면 다시 씀)."""
    si = manifest.get("share_info", {})
    lines = [f"[{si.get('church', '')}] {manifest.get('date', '')} {si.get('service', '')}"]
    if si.get("sermon_title"):
        sc = f" ({si['scripture']})" if si.get("scripture") else ""
        who = f" - {si['pastor']}" if si.get("pastor") else ""
        lines.append(f"📖 설교: {si['sermon_title']}{sc}{who}")
    if si.get("sermon_summary"):
        lines += ["", si["sermon_summary"]]
    links = [(it, it["youtube_url"]) for it in manifest["items"] if it.get("youtube_url")]
    order = {"설교": 0, "전체예배": 1, "쇼츠": 8}
    links.sort(key=lambda x: order.get(x[0]["type"], 5))
    if links:
        lines.append("")
        for it, url in links:
            name = "전체 예배" if it["type"] == "전체예배" else "쇼츠" if it["type"] == "쇼츠" else label(it["type"])
            lines.append(f"▶ {name}: {url}")
    else:
        lines += ["", "(유튜브에 올리면 여기에 영상 주소가 들어가요)"]
    text = "\n".join(lines)
    manifest["share"] = text
    (out / "공유문구.txt").write_text(text, "utf-8")


# ───────── 메인 작업 ─────────

def start(opts: dict) -> bool:
    with _lock:
        if STATE["running"]:
            return False
        STATE.update(running=True, step="준비", progress=0.0, log=[], error="", result_dir="", choose=None)
    threading.Thread(target=_run_safe, args=(opts,), daemon=True).start()
    return True


def _run_safe(opts):
    try:
        _run(opts)
        step("끝!", 1.0)
        subprocess.run(["osascript", "-e", 'display notification "예배 영상 작업이 끝났습니다" '
                        'with title "예배 영상 자동화" sound name "Glass"'])
    except Exception as e:  # noqa: BLE001
        STATE["error"] = str(e)
        log("❌ " + str(e))
        log(traceback.format_exc()[-1500:])
    finally:
        STATE.update(running=False, choose=None)


def thumb_target(it, video, work):
    """썸네일 인물 자리: 말하는 순서는 강대상의 주인공 얼굴 (못 찾으면 강대상 자리), 찬양은 없음."""
    p = it["part"]
    if p["type"] in ("찬양", "특송"):
        return None
    if not it.get("face"):
        it["face"] = render.face_center(video, p["start"], p["end"], work, it["key"])
    return it["face"] or (0.5, 0.3)


def make_thumb(it, video, work, out, plan, info, s, logo_src, dest: Path | None = None):
    """참고한 교회 채널 같은 썸네일: 인물은 오른쪽, 왼쪽에 날짜·제목·본문.
    dest를 주면 그 파일로만 만듦 (썸네일 후보 미리보기)."""
    p = it["part"]
    thumb = dest or out / f"썸네일_{it['key']}.jpg"
    target = thumb_target(it, video, work)
    if it.get("thumb_t") is not None:   # 고른 장면
        frame, face = thumbnail.frame_at(video, float(it["thumb_t"]), work, it["key"], target)
    else:
        frame, face = thumbnail.best_frame(video, p["start"], p["end"], work, it["key"], target=target)
    head = p["headline"]
    if p["type"] in ("설교", "전체예배") and plan.get("sermon_title"):   # 설교 제목을 썸네일 큰 글씨로
        head = two_lines(plan["sermon_title"])
    who = person_for(p, info, s)
    lbl = "전체 예배" if p["type"] == "전체예배" else label(p["type"])
    top = f"{info['date']}  {s['service_name']}" + ("" if p["type"] == "설교" else f" · {lbl}")
    if p["type"] in ("설교", "전체예배"):
        lines = [plan.get("scripture", ""), f"설교  {s['pastor_name']}" if s["pastor_name"] else ""]
    elif p["type"] == "찬양":
        lines = [who]
    else:
        lines = [f"{lbl}  {who}" if who else ""]
    lines = [x for x in lines if x]
    thumbnail.make(frame, p["type"], top, head, lines, logo_src, thumb, face)
    if dest is None:
        it["thumb"] = str(thumb)
        # 결과 화면에서 썸네일 사진을 다시 고를 때 쓰는 정보
        it["thumb_info"] = {"type": p["type"], "top": top, "head": head, "lines": lines,
                            "video": str(video), "start": p["start"], "end": p["end"], "target": target,
                            "t": it.get("thumb_t")}
    return thumb


CHOICE = threading.Event()   # 사이트에서 썸네일을 다 고르면 켜짐


def choose_thumbs(items, video, vinfo, work, out, plan, info, s, logo_src, ask: bool):
    """순서마다 썸네일 후보 장면을 찾고, ask면 사이트에 보여 주고 사람이 고를 때까지 기다림.
    안 물어보면(폴더 자동 시작) 가장 좋은 후보로 함."""
    step("썸네일 사진 후보 찾는 중", 0.52)
    cdir = out / "썸네일후보"
    board = []
    for it in items:
        if it.get("thumb_t") is not None:
            continue
        p = it["part"]
        target = thumb_target(it, video, work)
        ts = thumbnail.candidates(video, p["start"], p["end"], work, it["key"],
                                  (vinfo["width"], vinfo["height"]), target, 8 if ask else 1)
        if not ts:
            continue
        it["thumb_t"] = ts[0]
        if ask:
            cdir.mkdir(exist_ok=True)
            cands = []
            for i, t in enumerate(ts):
                f = cdir / f"{it['key']}_{i + 1}.jpg"
                make_thumb({**it, "thumb_t": t}, video, work, out, plan, info, s, logo_src, dest=f)
                cands.append({"t": t, "img": str(f)})
            board.append({"key": it["key"], "label": label(p["type"]), "cands": cands})
    if not board:
        return
    CHOICE.clear()
    STATE.update(choose=board, chosen=None)
    step("썸네일 사진을 골라 주세요", 0.53)
    log("썸네일 후보를 만들었어요. 화면에서 순서마다 마음에 드는 사진을 골라 주세요. (30분 동안 안 고르면 가장 좋은 사진으로 진행)")
    CHOICE.wait(1800)
    chosen = STATE.get("chosen") or {}
    for it in items:
        b = next((x for x in board if x["key"] == it["key"]), None)
        if b and str(chosen.get(it["key"], "")).isdigit():
            it["thumb_t"] = b["cands"][min(int(chosen[it["key"]]), len(b["cands"]) - 1)]["t"]
    STATE.update(choose=None)
    log("썸네일 사진을 정했어요. 영상을 만들게요.")


def choose(chosen: dict) -> bool:
    """사이트에서 고른 썸네일 번호 {순서 이름: 후보 번호(0부터)}."""
    if not STATE.get("choose"):
        return False
    STATE["chosen"] = chosen
    CHOICE.set()
    return True


def rethumb(out: Path, key: str, t: float) -> dict:
    """결과 화면에서 썸네일 사진을 다시 고름: 썸네일을 새로 만들고, 유튜브에 올렸으면 유튜브 썸네일도 바꿈."""
    mf = out / "result.json"
    m = json.loads(mf.read_text("utf-8"))
    it = next(x for x in m["items"] if x["key"] == key)
    ti = it["thumb_info"]
    work = BASE / "작업중" / Path(ti["video"]).stem
    work.mkdir(parents=True, exist_ok=True)
    frame, face = thumbnail.frame_at(Path(ti["video"]), t, work, key, tuple(ti["target"]) if ti["target"] else None)
    thumb = Path(it["thumb"])
    thumbnail.make(frame, ti["type"], ti["top"], ti["head"], ti["lines"], BASE / "assets" / "logo.png", thumb, face)
    ti["t"] = t
    msg = "썸네일을 바꿨어요."
    if it.get("youtube_url") and (BASE / "youtube_token.json").exists():
        from app import youtube
        try:
            youtube.set_thumbnail(youtube.service(BASE), it["youtube_url"].rsplit("/", 1)[-1], thumb)
            msg = "썸네일을 바꾸고 유튜브에도 적용했어요."
        except Exception as e:  # noqa: BLE001
            msg = f"썸네일은 바꿨지만 유튜브에 적용하지 못했어요: {e}"
    mf.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")
    return {"ok": True, "message": msg}


def thumb_candidates(out: Path, key: str) -> list:
    """결과 화면의 '썸네일 바꾸기': 후보 장면 8개를 찾아 미리보기 썸네일을 만듦."""
    m = json.loads((out / "result.json").read_text("utf-8"))
    it = next(x for x in m["items"] if x["key"] == key)
    ti = it["thumb_info"]
    video = Path(ti["video"])
    if not video.exists():
        raise RuntimeError("원본 예배 영상을 찾을 수 없어요. 영상 파일을 옮기거나 지웠나요?")
    work = BASE / "작업중" / video.stem
    work.mkdir(parents=True, exist_ok=True)
    vinfo = transcribe.probe(video)
    target = tuple(ti["target"]) if ti["target"] else None
    ts = thumbnail.candidates(video, ti["start"], ti["end"], work, key, (vinfo["width"], vinfo["height"]), target, 8)
    cdir = out / "썸네일후보"
    cdir.mkdir(exist_ok=True)
    res = []
    for i, t in enumerate(ts):
        frame, face = thumbnail.frame_at(video, t, work, key, target)
        f = cdir / f"{key}_다시_{i + 1}.jpg"
        thumbnail.make(frame, ti["type"], ti["top"], ti["head"], ti["lines"], BASE / "assets" / "logo.png", f, face)
        res.append({"t": t, "img": str(f)})
    return res


def _run(opts: dict):
    s = load_settings()
    opts = {**DEFAULT_OPTS, **opts}
    video = Path(opts["video"])
    if not video.exists():
        raise RuntimeError("영상 파일을 찾을 수 없어요.")
    info = {k: opts.get(k, "").strip() for k in ["date", "prayer_person", "recite_person", "sermon_title", "scripture"]}
    info["date"] = info["date"] or dt.date.fromtimestamp(video.stat().st_mtime).strftime("%Y.%m.%d")

    work = BASE / "작업중" / video.stem
    work.mkdir(parents=True, exist_ok=True)
    # 자막 글꼴: 프로그램에 든 프리텐다드를 작업 폴더에 복사해서 씀 (경로에 한글·빈칸이 있어도 안전하게)
    if fonts.app_font("SemiBold"):
        (work / "fonts").mkdir(exist_ok=True)
        for f in fonts.APP_FONTS.glob("*.otf"):
            if not (work / "fonts" / f.name).exists():
                shutil.copy(f, work / "fonts" / f.name)
        render.FONT_NAME, render.SUB_FONT, render.FONTS_DIR = "Pretendard SemiBold", "Pretendard Medium", "fonts"
    out = BASE / "결과" / f"{info['date']} {s['service_name']} ({time.strftime('%H%M')})"
    out.mkdir(parents=True, exist_ok=True)
    STATE["result_dir"] = str(out)
    video = transcribe.prepare(video, work, log)   # 캠코더 .mts는 .mov로 옮겨 담음
    vinfo = transcribe.probe(video)
    log(f"영상: {video.name} ({vinfo['width']}x{vinfo['height']}, {int(vinfo['duration'] // 60)}분)")

    # 1. 음성인식
    step("음성인식 중 (1시간 30분 영상이면 10~20분 걸려요)", 0.03)
    wav = work / "audio.wav"
    transcribe.extract_audio(video, wav)
    segs = transcribe.transcribe(wav, work / "transcript_v2.json", s["whisper_model"])  # v2: 단어별 시각
    timeline = transcribe.sound_timeline(wav)
    log(f"받아쓰기 {len(segs)}줄" + ("" if opts.get("subtitles") else " (자막 넣기가 꺼져 있어요)"))

    # 2. 순서 나누기 (옵션이 바뀌면 다시 물어봄)
    step("Claude가 예배 순서를 나누는 중", 0.40)
    key = json.dumps([sorted(opts["parts"]), opts.get("cut_ai"), opts.get("shorts"),
                      opts.get("shorts_count"), bool(opts.get("full_service")), info, "v5"], ensure_ascii=False)
    pwork = work / ("plan_" + hashlib.md5(key.encode()).hexdigest()[:8])
    pwork.mkdir(exist_ok=True)
    plan = analyze.analyze(segs, timeline, info, s, opts, vinfo["duration"], pwork)
    for k in ("sermon_title", "scripture"):   # 사이트에 직접 적은 설교 제목·본문이 우선
        if info.get(k):
            plan[k] = info[k]
    # 말로 하는 순서는 실제 첫 말·마지막 말에 맞춤 (걸어 나오고 들어가는 장면 빼기)
    e_all = cuts.energy(wav, work / "energy.npy")
    for p in plan["parts"]:
        if p["type"] in analyze.SNAP_TYPES and not p.get("snapped"):
            p["start"], p["end"] = cuts.snap_part(e_all, segs, p["start"], p["end"])
            p["snapped"] = True
            p["remove"] = [r for r in p.get("remove", []) if r["end"] > p["start"] and r["start"] < p["end"]]
    plan["chapters"] = [{"type": p["type"], "start": p["start"]} for p in plan["parts"]]
    (pwork / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), "utf-8")
    for p in plan["parts"]:
        log(f"  · {label(p['type'])}: {analyze._fmt(p['start'])} ~ {analyze._fmt(p['end'])}")
    if plan.get("notes"):
        log(f"  참고: {plan['notes']}")
    if not plan["parts"] and not plan["shorts"] and not opts.get("full_service"):
        raise RuntimeError("고른 순서를 영상에서 찾지 못했어요.")

    # 자막 오타 고치기: 설정의 '자주 틀리는 말' + Claude가 찾은 것
    if opts.get("fix_typos"):
        fixes = transcribe.parse_fix_lines(s.get("word_fixes", ""))
        fixes += [(f["wrong"], f["right"]) for f in plan.get("fixes", [])]
        segs = transcribe.apply_fixes(segs, fixes)
        if fixes:
            log(f"자막 오타 {len(fixes)}가지 고침")

    # 3. 컷편집 계산
    step("컷편집 계산", 0.50)
    e = cuts.energy(wav, work / "energy.npy") if opts.get("cut_silence") else None
    items, used = [], set()
    for p in plan["parts"]:
        no_cut = p["type"] == "설교" and not opts.get("cut_sermon")   # 설교는 기본으로 자르지 않음
        removes = [] if no_cut else [(r["start"], r["end"]) for r in p.get("remove", [])]
        if e is not None and p["type"] not in ("찬양", "특송") and not no_cut:
            removes += cuts.silences(e, p["start"], p["end"])
        ranges = render.snap_ranges(cuts.keep_ranges(p["start"], p["end"], removes),
                                    vinfo["fps_num"] / vinfo["fps_den"])
        kept = sum(b - a for a, b in ranges)
        if len(ranges) > 1:
            log(f"  · {label(p['type'])}: {len(ranges) - 1}군데 잘라서 {int(p['end'] - p['start'] - kept)}초 줄임")
        want_subs = opts.get("subtitles") and (p["type"] not in ("찬양", "특송") or opts.get("subtitles_praise"))
        cs = render.cues(segs, p["start"], p["end"], 30) if want_subs else []
        log(f"  · {label(p['type'])} 자막 {len(cs)}줄" if want_subs else f"  · {label(p['type'])} 자막 안 넣음 (설정)")
        title = title_for(p, plan, info, s)
        items.append({"key": file_name(title, used), "type": p["type"], "part": p, "ranges": ranges,
                      "cues": cs, "subs": len(cs), "title": title,
                      "description": description_for(p, plan, info, s), "duration": round(kept),
                      "thumb_t": (opts.get("thumb_times") or {}).get(p["type"])})

    # 3-1. 찬양·특송 말고는 얼굴 쪽으로 살짝 확대
    zoom = float(s.get("face_zoom") or 1)
    if zoom > 1:
        for it in items:
            if it["type"] in ("찬양", "특송"):
                continue
            p = it["part"]
            c = render.face_center(video, p["start"], p["end"], work, it["key"])
            it["face"] = c
            # 영상 꾸미기를 켜면 설교는 조금 더 가까이 (성경 구절 때 넓은 화면으로 바뀌는 차이가 느껴지게)
            z = max(zoom, 1.35) if opts.get("style_fx") and it["type"] == "설교" else zoom
            it["box"] = render.zoom_box(vinfo["width"], vinfo["height"], c, z)
            log(f"  · {label(p['type'])}: " + ("얼굴 쪽으로 살짝 확대" if c else "얼굴을 못 찾아서 가운데를 살짝 확대"))

    logo_src = BASE / "assets" / "logo.png"
    logo_png = None
    if opts.get("logo"):
        if logo_src.exists():
            logo_png = render.logo_frame(logo_src, vinfo["width"], vinfo["height"], s["logo_position"],
                                         float(s["logo_width_ratio"]), float(s["logo_opacity"]), out / "로고_화면크기.png")
        else:
            log("⚠ 로고가 없어요. 설정에서 로고를 넣어 주세요. 로고 없이 진행합니다.")

    # 이름 자막 그림 (MP4와 파이널컷 프로젝트 둘 다 씀)
    if opts.get("name_cards"):
        for it in items:
            title, sub = name_card(it["part"], plan, info, s)
            it["card"] = render.name_card_png(title, sub, thumbnail.COLORS.get(it["type"], (120, 120, 120)),
                                              vinfo["width"], vinfo["height"], work / f"이름자막_{it['key']}.png")

    # 3-2. 썸네일 사진 고르기 (사이트에서 시작했으면 후보를 보여 주고 사람이 고름)
    if opts.get("thumbnails") or opts.get("style_fx"):
        choose_thumbs(items, video, vinfo, work, out, plan, info, s, logo_src, bool(opts.get("pick_thumbs")))

    # 4. 영상 또는 프로젝트 파일
    mode = opts.get("output", "fcp")
    fcp_app, fcp_ver = find_fcp()
    if mode == "fcp" and sys.platform == "darwin" and not fcp_app:
        log("이 맥에 파이널컷이 없어서 자동 완성으로 만들어요.")
        mode = "mp4"
    if mode in ("fcp", "resolve"):
        step("편집 프로젝트 파일 만드는 중", 0.55)
        fv = fcp_ver if mode == "fcp" else ""
        iso = _ver(fv) >= (10, 6, 6)   # '목소리 분리'는 파이널컷 10.6.6부터
        fx = opts.get("style_fx")
        gdir = out / "파이널컷_그림"
        gdir.mkdir(exist_ok=True)
        projs = []
        for it in items:
            # 완성 영상과 똑같이: 제목 카드, 성경 구절(그동안 넓은 화면), 끝 어둡게
            intro = make_thumb(it, video, work, out, plan, info, s, logo_src) if fx else None
            qs = []
            if fx and it["type"] == "설교" and plan.get("quotes"):
                qq = plan["quotes"]
                for k, (a, b, t) in enumerate(cuts.remap_cues(
                        [(q["start"], q["end"], str(n)) for n, q in enumerate(qq)], it["ranges"])):
                    png = render.quote_png(qq[int(t)]["ref"], qq[int(t)]["text"], vinfo["width"], vinfo["height"],
                                           gdir / f"{it['key']}_구절{k + 1}.png")
                    qs.append((a, b, png))
                if qs:
                    log(f"  · 설교: 성경 구절 {len(qs)}곳을 화면에 띄워요")
            projs.append({"name": it["key"], "ranges": it["ranges"], "cues": it["cues"], "card": it.get("card"),
                          "clean": clean_kind(it, opts), "box": it.get("box"), "quotes": qs,
                          "intro": intro, "fade": bool(fx)})
        title_ev = f"{info['date']} {s['service_name']}"
        lib = FCP_LIBRARY if mode == "fcp" and sys.platform == "darwin" else None
        f = fcpxml.build(projs, video, vinfo, logo_png, title_ev, out / "편집프로젝트.fcpxml", voice_isolation=iso,
                         library=lib)
        # 혹시 파이널컷이 못 열면 쓸 예비 파일: 파이널컷 효과(제목 카드·전환·자막 제목)를 빼고 자막은 캡션으로
        fcpxml.build(projs, video, vinfo, logo_png, title_ev, out / "편집프로젝트_예비.fcpxml", rich=False, library=lib)
        if opts.get("audio_clean"):
            log("음질 보정을 켜 두었어요: " + ("목소리 분리, " if iso else "") + "잡음·웅웅거림 제거, 목소리 또렷하게, 소리 크기 맞춤")
        for it in items:
            if it["cues"]:
                render.write_srt(cuts.remap_cues(it["cues"], it["ranges"]), out / f"{it['key']}.srt")
        if mode == "fcp":
            app, ver = open_in_fcp(f)
            log(f"파이널컷 {ver}({app})으로 열었어요. 보관함 '{FCP_LIBRARY.stem}'(동영상 폴더)에 순서별 프로젝트가 생겨요.")
            log("파이널컷이 못 열면 결과 폴더의 '편집프로젝트_예비.fcpxml'을 여세요.")
        else:
            log("다빈치 리졸브: 파일 → 가져오기 → 타임라인 에서 '편집프로젝트.fcpxml'을 고르세요.")
    else:
        for n, it in enumerate(items):
            step(f"영상 만드는 중: {it['key']}", 0.55 + 0.25 * n / max(1, len(items)))
            cs_out = cuts.remap_cues(it["cues"], it["ranges"]) if it["cues"] else None
            if cs_out:
                render.write_srt(cs_out, out / f"{it['key']}.srt")
            mp4 = out / f"{it['key']}.mp4"
            fx = opts.get("style_fx")
            intro = make_thumb(it, video, work, out, plan, info, s, logo_src) if fx else None
            lg = logo_png
            qs = None
            if fx and it["type"] == "설교" and plan.get("quotes"):
                qq = plan["quotes"]   # 순번을 글 대신 넘겨서 컷편집 뒤 시각으로 옮긴 다음 되찾음
                qs = [(a, b, qq[int(t)]["ref"], qq[int(t)]["text"]) for a, b, t in cuts.remap_cues(
                    [(q["start"], q["end"], str(n)) for n, q in enumerate(qq)], it["ranges"])]
                log(f"  · 설교: 성경 구절 {len(qs)}곳을 화면에 띄워요")
            render.render_part(video, it["ranges"], mp4, work, vinfo, cs_out, lg, log,
                               it.get("card"), opts.get("loudnorm"), it.get("box"),
                               qs, intro, bool(fx), clean_kind(it, opts))
            it["file"] = str(mp4)

    # 4-1. 전체 예배 영상 (로고 + 소리 맞춤, 설명란에 순서별 챕터)
    if opts.get("full_service"):
        step("전체 예배 영상 만드는 중 (10~20분)", 0.78)
        full_part = {"type": "전체예배"}
        full_title = title_for(full_part, plan, info, s)
        mp4 = out / f"{file_name(full_title, used)}.mp4"
        render.render_part(video, [(0.0, vinfo["duration"])], mp4, work, vinfo, None, logo_png, log,
                           None, opts.get("loudnorm"))
        sermon = next((p for p in plan["parts"] if p["type"] == "설교"), None)
        ch = chapters_text(plan, vinfo["duration"])
        desc = [f"{s['church_name']} {info['date']} {s['service_name']} 전체 영상"]
        if plan.get("sermon_title"):
            desc.append(f"설교: {plan['sermon_title']}" + (f" ({plan['scripture']})" if plan.get("scripture") else "")
                        + (f" - {s['pastor_name']}" if s["pastor_name"] else ""))
        if ch:
            desc += ["", ch]
        desc += ["", s.get("description_footer", "")]
        full_part.update(start=sermon["start"] if sermon else 0.0, end=sermon["end"] if sermon else vinfo["duration"],
                         headline=sermon["headline"] if sermon else s["service_name"])
        items.insert(0, {"key": mp4.stem, "type": "전체예배", "part": full_part, "file": str(mp4),
                         "duration": round(vinfo["duration"]), "title": full_title,
                         "description": "\n".join(desc)})
        if ch:
            log("전체 영상 챕터:\n" + ch)

    # 5. 썸네일 (영상 꾸미기를 켜면 영상 앞 제목 카드로 쓰려고 이미 만들어 둠)
    if opts.get("thumbnails"):
        step("썸네일 만드는 중", 0.82)
        for it in items:
            if not it.get("thumb"):
                make_thumb(it, video, work, out, plan, info, s, logo_src)

    # 6. 쇼츠
    if opts.get("shorts"):
        for n, sh in enumerate(plan["shorts"], 1):
            step(f"쇼츠 만드는 중 {n}/{len(plan['shorts'])}", 0.86)
            mp4 = out / f"{re.sub(r'[^0-9]', '', info['date'])} 쇼츠 {n}.mp4"
            ov = work / f"shorts_overlay_{n}.png"
            src = f"{info['date']}  「{plan['sermon_title']}」 설교 중" if plan.get("sermon_title") else info["date"]
            render.shorts_overlay(sh["hook"], logo_src, s["church_name"], ov, src)
            cs = cuts.remap_cues(render.cues(segs, sh["start"], sh["end"], 12), [(sh["start"], sh["end"])]) \
                if opts.get("subtitles") else None
            fc = next((it.get("face") for it in items if it["type"] == "설교"), None)                 or render.face_center(video, sh["start"], sh["end"], work, mp4.stem, 6)
            render.render_short(video, sh["start"], sh["end"], mp4, work, cs, ov, log,
                                opts.get("loudnorm"), vinfo.get("has_audio", True), fc,
                                "voice" if opts.get("audio_clean") else None)
            prev = out / f"미리보기_쇼츠_{n}.jpg"   # 결과 화면용 (쇼츠는 유튜브가 썸네일 등록을 막아서 올리지 않음)
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", "1.5", "-i", str(mp4), "-frames:v", "1",
                            "-vf", "scale=-2:480", str(prev)])
            items.append({"key": mp4.stem, "type": "쇼츠", "file": str(mp4), "duration": round(sh["end"] - sh["start"]),
                          "subs": len(cs or []),
                          "preview": str(prev) if prev.exists() else "",
                          "title": f"{sh['title']} #Shorts"[:100],
                          "description": "\n".join(x for x in [
                              sh["title"], "",
                              ("📖 「" + plan["sermon_title"] + "」"
                               + (f" ({plan['scripture']})" if plan.get("scripture") else "") + " 설교 중")
                              if plan.get("sermon_title") else "",
                              f"🎙️ {s['pastor_name']}" if s["pastor_name"] else "",
                              f"⛪ {s['church_name']} {info['date']} {s['service_name']}", "",
                              "#Shorts " + hashtags(s, "설교")] if x is not None)})

    # 결과 기록 (결과 화면이 이걸 읽음)
    manifest = {"mode": mode, "date": info["date"], "privacy": opts.get("privacy", "private"),
                "fcpxml": str(out / "편집프로젝트.fcpxml") if mode != "mp4" else "",
                "share_info": {"church": s["church_name"], "service": s["service_name"], "pastor": s["pastor_name"],
                               "sermon_title": plan.get("sermon_title", ""), "scripture": plan.get("scripture", ""),
                               "sermon_summary": plan.get("sermon_summary", "")},
                "items": [{k: v for k, v in it.items() if k not in ("part", "ranges", "cues", "card")} for it in items]}
    write_share(out, manifest)
    (out / "result.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
    shutil.copy(pwork / "plan.json", out / "구간정보.json")
    if plan.get("sermon_summary"):
        log("공유 문구를 만들었어요 (결과 화면에서 복사할 수 있어요).")

    # 7. 유튜브 (MP4 모드에서 자동 업로드를 골랐을 때)
    if opts.get("youtube") and mode == "mp4":
        step("유튜브에 올리는 중", 0.90)
        upload_items(out, [it["key"] for it in manifest["items"]])
    elif opts.get("youtube"):
        log("파이널컷/리졸브에서 내보낸 뒤, 결과 화면에서 '내보낸 파일로 올리기'를 누르면 유튜브에 올라가요.")


def upload_items(out: Path, keys: list, files: dict | None = None):
    """결과 폴더의 항목들을 유튜브에 올립니다. files로 다른 파일(파이널컷에서 내보낸 것)을 지정할 수 있음."""
    from app import youtube
    s = load_settings()
    mf = out / "result.json"
    manifest = json.loads(mf.read_text("utf-8"))
    if not (BASE / "youtube_token.json").exists():
        log("⚠ 유튜브가 아직 연결되지 않아서 올리지 않았어요. 설정에서 연결한 뒤 결과 화면의 '유튜브 올리기'를 누르세요.")
        return
    try:
        yt = youtube.service(BASE)
    except youtube.NeedLogin as e:
        log("⚠ " + str(e) + " 영상은 결과 폴더에 있어요.")
        return
    tags = [t.strip() for t in s["youtube_tags"].split(",") if t.strip()] + [s["church_name"]]
    order = sorted(manifest["items"], key=lambda it: {"설교": 0, "전체예배": 1}.get(it["type"], 2))
    for it in order:
        if it["key"] not in keys or it.get("youtube_url"):
            continue
        f = Path((files or {}).get(it["key"]) or it.get("file", ""))
        if not f.is_file():
            log(f"⚠ {it['key']}: 올릴 영상 파일이 없어요.")
            continue
        log(f"  {it['key']} 올리는 중...")
        try:
            vid = youtube.upload(yt, f, it["title"], it["description"], tags + [it["type"]],
                                 manifest.get("privacy", "private"), s["youtube_category_id"],
                                 Path(it["thumb"]) if it.get("thumb") else None,
                                 s["playlists"].get(it["type"], ""), log)
        except youtube.QuotaError:
            log("⚠ 오늘 유튜브 업로드 한도를 다 썼어요. 내일 결과 화면에서 다시 '유튜브 올리기'를 누르면 나머지가 올라갑니다.")
            break
        it["youtube_url"] = f"https://youtu.be/{vid}"
        write_share(out, manifest)
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
        log(f"    → {it['youtube_url']}")


def upload_async(out: Path, keys: list, files: dict | None = None) -> bool:
    with _lock:
        if STATE["running"]:
            return False
        STATE.update(running=True, step="유튜브에 올리는 중", progress=0.9, error="", result_dir=str(out))

    def go():
        try:
            upload_items(out, keys, files)
            step("업로드 끝!", 1.0)
        except Exception as e:  # noqa: BLE001
            STATE["error"] = str(e)
            log("❌ " + str(e))
        finally:
            STATE["running"] = False
    threading.Thread(target=go, daemon=True).start()
    return True


# ───────── '예배영상 넣는곳' 폴더 지켜보기 ─────────

def auto_opts() -> dict:
    """폴더에 넣었을 때 쓸 체크 항목: 사이트에서 '기본으로 저장'한 것, 없으면 전부 자동."""
    return {**DEFAULT_OPTS, **(load_settings().get("default_opts") or {})}


def watch_once(seen_sizes: dict) -> str | None:
    """'넣는곳' 폴더를 한 번 살펴보고, 복사가 끝난 새 영상이 있으면 작업을 시작합니다. 시작한 파일 이름을 돌려줌."""
    if not load_settings().get("watch_folder", True) or STATE["running"]:
        return None
    record = BASE / "작업중" / "자동시작_기록.json"
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    done = set(json.loads(record.read_text("utf-8"))) if record.exists() else set()
    for f in sorted(WATCH_DIR.iterdir(), key=lambda x: x.stat().st_mtime):
        if f.suffix.lower() not in VIDEO_EXT or f.name.startswith("."):
            continue
        size = f.stat().st_size
        tag = f"{f.name}|{size}"
        if tag in done:
            continue
        # 복사가 다 끝났는지: 지난번 확인 때와 크기가 같고, 마지막 수정 후 1분이 지났을 때
        if seen_sizes.get(f.name) != size or time.time() - f.stat().st_mtime < 60:
            seen_sizes[f.name] = size
            continue
        done.add(tag)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(sorted(done), ensure_ascii=False), "utf-8")
        if start({**auto_opts(), "video": str(f)}):
            log(f"📂 '{WATCH_DIR.name}' 폴더에서 새 영상을 찾아 자동으로 시작합니다: {f.name}")
            name = f.name[:40].replace('"', "")
            subprocess.run(["osascript", "-e", f'display notification "{name} 작업을 시작했어요" '
                            'with title "예배 영상 자동화"'])
            return f.name
        return None
    return None


def _watch_loop():
    seen_sizes, last_err = {}, ""
    while True:
        time.sleep(30)
        try:
            watch_once(seen_sizes)
            last_err = ""
        except Exception as e:  # noqa: BLE001
            if str(e) != last_err:  # 같은 문제는 한 번만 알림
                last_err = str(e)
                log(f"⚠ '{WATCH_DIR.name}' 폴더를 확인하지 못했어요: {e}")


def start_watch():
    try:
        WATCH_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    threading.Thread(target=_watch_loop, daemon=True).start()


def clean_kind(it: dict, opts: dict):
    """음질 보정 종류: 찬양은 악기 소리를 살리고, 나머지는 말소리를 또렷하게."""
    if not opts.get("audio_clean"):
        return None
    return "music" if it.get("type") == "찬양" else "voice"


def _ver(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.split(".")[:3])
    except ValueError:
        return ()


def find_fcp() -> tuple:
    """맥에 깔린 파이널컷 중 가장 새 버전 (경로, 버전). 없으면 (None, "")."""
    import glob
    import plistlib
    if sys.platform != "darwin":
        return None, ""
    found = set()
    for d in ("/Applications", str(Path.home() / "Applications")):
        found.update(glob.glob(d + "/*Final Cut*.app") + glob.glob(d + "/*/*Final Cut*.app"))
    try:
        r = subprocess.run(["mdfind", "kMDItemCFBundleIdentifier == 'com.apple.FinalCut*'"],
                           capture_output=True, text=True, timeout=10)
        found.update(x for x in r.stdout.splitlines() if x.endswith(".app"))
    except Exception:  # noqa: BLE001
        pass
    best = (None, "")
    for app in found:
        try:
            info = plistlib.loads((Path(app) / "Contents/Info.plist").read_bytes())
        except Exception:  # noqa: BLE001
            continue
        if not str(info.get("CFBundleIdentifier", "")).startswith("com.apple.FinalCut"):
            continue
        v = str(info.get("CFBundleShortVersionString", ""))
        if best[0] is None or _ver(v) > _ver(best[1]):
            best = (app, v)
    return best


FCP_LIBRARY = Path.home() / "Movies" / "교회 영상.fcpbundle"   # 아이클라우드가 아닌 '동영상' 폴더 (파이널컷은 아이클라우드에 보관함을 못 만듦)


def _running_fcps() -> list:
    """지금 켜져 있는 파이널컷들의 .app 경로."""
    try:
        r = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=10)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for line in r.stdout.splitlines():
        if "Final Cut" in line and ".app/Contents/MacOS/" in line:
            out.append(line.split(".app/Contents/MacOS/")[0] + ".app")
    return out


def open_in_fcp(f: Path) -> tuple:
    """가장 새 파이널컷으로 파일을 엶. 옛날 파이널컷이 켜져 있으면 먼저 끔(파이널컷은 끌 때 자동 저장됨)."""
    import time
    app, ver = find_fcp()
    if not app:
        subprocess.run(["open", str(f)])
        return None, ""
    best = os.path.realpath(app)
    old = [a for a in _running_fcps() if os.path.realpath(a) != best]
    for a in old:
        subprocess.run(["osascript", "-e", f'tell application "{a}" to quit'], capture_output=True, timeout=60)
    for _ in range(40):
        if not [a for a in _running_fcps() if os.path.realpath(a) != best]:
            break
        time.sleep(0.5)
    if [a for a in _running_fcps() if os.path.realpath(a) != best]:
        subprocess.run(["open", "-n", "-a", app, str(f)])   # 옛날 것이 안 꺼지면 새 것을 따로 띄움
    else:
        subprocess.run(["open", "-a", app, str(f)])
    return app, ver


def fcp_version() -> str:
    return find_fcp()[1]
