"""1단계: 오디오 추출, 음성인식(Whisper), 음악/말 구분."""
import json
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

# Whisper가 조용한 구간이나 음악에서 자주 지어내는 문장들
HALLUCINATIONS = [
    "시청해주셔서 감사합니다", "시청해 주셔서 감사합니다", "구독과 좋아요",
    "MBC 뉴스", "KBS 뉴스", "SBS 뉴스", "자막 제공", "자막 by", "다음 영상에서 만나요",
]


def probe(video: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate,sample_rate,channels:format=duration",
         "-of", "json", str(video)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    d = json.loads(r.stdout)
    vs = next(s for s in d["streams"] if s.get("codec_type") == "video")
    au = next((s for s in d["streams"] if s.get("codec_type") == "audio"), {})
    num, den = (int(x) for x in vs.get("r_frame_rate", "30/1").split("/"))
    if num == 0 or den == 0:
        num, den = 30, 1
    return {"width": int(vs["width"]), "height": int(vs["height"]),
            "duration": float(d["format"]["duration"]), "fps_num": num, "fps_den": den,
            "audio_rate": int(au.get("sample_rate", 48000)), "audio_channels": int(au.get("channels", 2)),
            "has_audio": bool(au)}


def apply_fixes(segs: list, fixes: list) -> list:
    """자주 틀리는 말 고치기. fixes: [(틀린말, 바른말), ...]"""
    fixes = [(a, b) for a, b in fixes if len(a) >= 2 and a != b]
    if not fixes:
        return segs
    out = []
    for s in segs:
        t = s["text"]
        for a, b in fixes:
            t = t.replace(a, b)
        out.append({**s, "text": t})
    return out


def parse_fix_lines(text: str) -> list:
    """설정의 '틀린말 = 바른말' 줄들을 읽습니다."""
    out = []
    for line in (text or "").splitlines():
        if "=" in line:
            a, b = line.split("=", 1)
            out.append((a.strip(), b.strip()))
    return out


def prepare(video: Path, work: Path, log=print) -> Path:
    """캠코더 .mts(AVCHD) 같은 방송용 형식은 중간으로 정확히 건너뛰지 못해서 소리·화면이 어긋남.
    다시 압축하지 않고 .mov로 옮겨 담기만 함 (몇 초, 화질 그대로). 파이널컷도 이 파일은 바로 열 수 있음."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if "mpegts" not in r.stdout:
        return video
    out = work / f"{video.stem}_변환.mov"
    if not out.exists():
        log("캠코더 영상 형식이라 편집하기 좋은 형식으로 옮겨 담는 중 (화질 그대로)")
        tmp = work / f"{video.stem}_변환.part.mov"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video), "-map", "0:v:0", "-map", "0:a?",
                        "-c", "copy", "-dn", "-sn", str(tmp)], check=True, stdin=subprocess.DEVNULL)
        tmp.replace(out)
    return out


def extract_audio(video: Path, wav: Path):
    if wav.exists():
        return
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video),
                    "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], check=True)


def _clean(segs: list) -> list:
    out = []
    for s in segs:
        t = s["text"].strip()
        if not t:
            continue
        if any(h in t for h in HALLUCINATIONS):
            continue
        if s.get("no_speech_prob", 0) > 0.7 and s.get("avg_logprob", 0) < -1.0:
            continue
        # 같은 문장이 4번 넘게 연속 반복되면 지어낸 것으로 보고 버림
        if len(out) >= 4 and all(o["text"] == t for o in out[-4:]):
            continue
        # 한 글자/구절이 계속 반복되는 경우 ("아 아 아 아 ...")
        if re.fullmatch(r"(.{1,4})(\s*\1){5,}", t):
            continue
        s["text"] = t
        out.append(s)
    return out


def _split_by_words(seg: dict, gap: float = 0.7, max_len: float = 10.0) -> list:
    """단어별 시각으로 줄을 다시 나눔: 줄의 시작·끝을 실제 첫 단어·마지막 단어에 맞추고,
    말이 잠깐 끊기는 곳(0.7초 이상)에서 줄을 나눔. 자막이 말보다 먼저/늦게 뜨는 문제를 막음."""
    words = [w for w in seg.get("words") or [] if str(w.get("word", "")).strip()]
    if not words:
        return [seg]
    out, cur = [], []
    for w in words:
        if cur and (float(w["start"]) - float(cur[-1]["end"]) >= gap or float(w["end"]) - float(cur[0]["start"]) > max_len):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    res = []
    for ws in out:
        text = "".join(str(w["word"]) for w in ws).strip()
        if text:
            res.append({"start": round(float(ws[0]["start"]), 2), "end": round(float(ws[-1]["end"]), 2), "text": text,
                        "no_speech_prob": seg.get("no_speech_prob", 0), "avg_logprob": seg.get("avg_logprob", 0)})
    return res


def transcribe(wav: Path, out_json: Path, model: str) -> list:
    if out_json.exists():
        return json.loads(out_json.read_text("utf-8"))
    import mlx_whisper
    # word_timestamps: 단어마다 시각을 재서 자막을 실제 말에 맞춤
    # hallucination_silence_threshold: 조용한 곳에서 지어낸 문장을 건너뜀
    r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=model, language="ko",
                               condition_on_previous_text=False, verbose=False,
                               word_timestamps=True, hallucination_silence_threshold=2.0)
    segs = []
    for s in r["segments"]:
        base = {"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2),
                "text": s["text"], "no_speech_prob": float(s.get("no_speech_prob", 0)),
                "avg_logprob": float(s.get("avg_logprob", 0)), "words": s.get("words")}
        segs += _split_by_words(base)
    for s in segs:
        s.pop("words", None)
    segs = _clean(segs)
    out_json.write_text(json.dumps(segs, ensure_ascii=False, indent=1), "utf-8")
    return segs


def sound_timeline(wav: Path, win: float = 10.0) -> str:
    """10초마다 M(음악·노래), S(말), .(조용함) 한 글자씩.

    말은 단어 사이사이 소리가 뚝뚝 끊기고, 음악은 소리가 계속 이어진다는 점을 이용합니다.
    """
    with wave.open(str(wav)) as w:
        sr = w.getframerate()
        n_total = w.getnframes()
        hop = int(sr * 0.025)              # 25ms 단위 에너지
        per_win = int(win / 0.025)
        chunk = hop * per_win
        out = []
        for _ in range(0, n_total, chunk):
            raw = w.readframes(chunk)
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            n = len(x) // hop
            if n < per_win // 2:
                break
            e = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-10)
            top = np.percentile(e, 90)
            if top < 0.003:
                out.append(".")
                continue
            gaps = float((e < top * 0.12).mean())
            out.append("M" if gaps < 0.06 else "S")
    return "".join(out)
