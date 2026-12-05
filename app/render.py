"""MP4 만들기: 구간 자르기 + 컷편집 + 자막 + 로고, 쇼츠(세로 영상)."""
import hashlib
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app import fonts

FONT_NAME = "Apple SD Gothic Neo"
FONTS_DIR = "/System/Library/Fonts"
SUB_FONT = "Apple SD Gothic Neo"   # 자막 글꼴 (프리텐다드가 있으면 Pretendard Medium)
_HAS_SUBTITLES = None


def has_subtitle_filter() -> bool:
    global _HAS_SUBTITLES
    if _HAS_SUBTITLES is None:
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        _HAS_SUBTITLES = " subtitles " in r.stdout
    return _HAS_SUBTITLES


# ───────── 자막 ─────────

def _chunks(text: str, max_chars: int) -> list:
    out, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > max_chars:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def cues(segs: list, t0: float, t1: float, max_chars: int) -> list:
    """[t0,t1] 안의 자막을 (시작, 끝, 글) 목록으로. 시각은 원본 영상 기준."""
    out = []
    for s in segs:
        a, b = s["start"], s["end"]
        if b <= t0 or a >= t1:
            continue
        # 경계에 살짝 걸친 줄(앞 순서 사회자 소개 등)은 넣지 않음
        if min(b, t1) - max(a, t0) < max(0.8, 0.5 * (b - a)):
            continue
        parts = _chunks(s["text"], max_chars)
        total = sum(len(p) for p in parts) or 1
        # 음성인식이 짧은 글에 긴 시간을 붙이면(뒤 내용을 못 알아들은 경우) 자막이 너무 오래 떠 있음
        b = min(b, a + 1.5 + 0.35 * total)
        t = a
        for p in parts:
            d = (b - a) * len(p) / total
            ca, cb = max(t, t0), min(t + d, t1)
            if cb - ca >= 0.3:
                out.append((ca, cb, p))
            t += d
    return out


def _ts_srt(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d},{ms % 1000:03d}"


def _ts_ass(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs % 360000 // 6000:02d}:{cs % 6000 // 100:02d}.{cs % 100:02d}"


def write_srt(cs: list, path: Path):
    lines = []
    for i, (a, b, t) in enumerate(cs, 1):
        lines += [str(i), f"{_ts_srt(a)} --> {_ts_srt(b)}", t, ""]
    path.write_text("\n".join(lines), "utf-8")


def _ass_text(t: str) -> str:
    return t.replace("{", "(").replace("}", ")").replace("\n", " ")


def write_ass(cs: list, path: Path, w: int, h: int, font_size: int, margin_v: int, outline: int,
              align: int = 2, top: int | None = None, quotes: list | None = None):
    """align 2 = 아래 가운데(margin_v는 아래에서), 8 = 위 가운데(top이 글씨 윗선).
    quotes: [(시작, 끝, 장·절, 구절)] — 그 동안은 일반 자막을 숨기고 구절 박스를 보여 줌."""
    if align == 8 and top is not None:
        margin_v = top
    if quotes:
        cs = [c for c in cs if not any(c[0] < b and a < c[1] for a, b, _, _ in quotes)]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{SUB_FONT},{font_size},&H00FFFFFF,&H000000FF,&H60000000,&H00000000,0,0,0,0,100,100,0,0,1,{outline},0,{align},{w // 12},{w // 12},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    blur = "{\\blur" + str(max(2, outline * 2)) + "}"   # 딱딱한 테두리 대신 은은하게 번지는 그림자
    ev = [f"Dialogue: 0,{_ts_ass(a)},{_ts_ass(b)},Default,,0,0,0,,{blur}{_ass_text(t)}" for a, b, t in cs]
    path.write_text(head + "\n".join(ev) + "\n", "utf-8")


def sub_track(cs: list, w: int, h: int, font_size: int, outline: int, work: Path, stem: str,
              align: int = 2, margin_v: int = 0, top: int | None = None, quotes: list | None = None):
    """ffmpeg에 자막 기능(libass)이 없을 때: 자막을 그림으로 그려 '그림 이어 붙이기' 목록을 만듦.
    돌려주는 값: (목록 파일, 띠를 올릴 y) — ffmpeg에 -f concat 으로 넣고 overlay 하면 됨. 자막이 없으면 None.
    모양은 write_ass와 같게: 흰 글씨 + 은은하게 번지는 검은 테두리, 가로 여백 w/12, 줄 바꿈은 폭에 맞춰."""
    if quotes:
        cs = [c for c in cs if not any(c[0] < b and a < c[1] for a, b, _, _ in quotes)]
    cs = [c for c in cs if c[1] > c[0] and str(c[2]).strip()]
    if not cs:
        return None
    font = fonts.weight("Medium", font_size)
    maxw = w - 2 * (w // 12)
    line_h = round(font_size * 1.28)
    pad = outline * 4 + 6
    rows = 3
    band_h = rows * line_h + 2 * pad
    y0 = (top - pad) if align == 8 and top is not None else (h - margin_v - band_h + pad)
    d = work / f"자막그림_{hashlib.md5(stem.encode()).hexdigest()[:10]}"
    d.mkdir(parents=True, exist_ok=True)

    def wrap(text):
        lines, cur = [], ""
        for word in _ass_text(str(text)).split():
            t = (cur + " " + word).strip()
            if cur and font.getlength(t) > maxw:
                lines.append(cur)
                cur = word
            else:
                cur = t
        if cur:
            lines.append(cur)
        return lines[-rows:] if len(lines) > rows else lines

    def draw(lines, path):
        img = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        n = len(lines)
        ys = [pad + i * line_h for i in range(n)] if align == 8 else \
             [band_h - pad - (n - i) * line_h for i in range(n)]
        shade = Image.new("RGBA", (w, band_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shade)
        for ln, y in zip(lines, ys):
            sd.text((w / 2, y), ln, font=font, anchor="ma", fill=(0, 0, 0, 170),
                    stroke_width=outline + 1, stroke_fill=(0, 0, 0, 170))
        img = Image.alpha_composite(img, shade.filter(ImageFilter.GaussianBlur(max(2, outline * 2) * 0.6)))
        td = ImageDraw.Draw(img)
        for ln, y in zip(lines, ys):
            td.text((w / 2, y), ln, font=font, anchor="ma", fill=(255, 255, 255, 255),
                    stroke_width=max(1, outline // 2), stroke_fill=(0, 0, 0, 140))
        img.save(path)

    blank = d / "blank.png"
    Image.new("RGBA", (w, band_h), (0, 0, 0, 0)).save(blank)
    q = lambda p: "file '" + p.resolve().as_posix().replace("'", "'\\''") + "'"
    out, cur = ["ffconcat version 1.0"], 0.0
    for k, (a, b, t) in enumerate(sorted(cs, key=lambda c: c[0])):
        a = max(a, cur)
        if b - a < 0.05:
            continue
        if a - cur > 0.001:
            out += [q(blank), f"duration {a - cur:.3f}"]
        png = d / f"{k:05d}.png"
        draw(wrap(t), png)
        out += [q(png), f"duration {b - a:.3f}"]
        cur = b
    out += [q(blank), "duration 1", q(blank)]
    lst = d / "목록.ffconcat"
    lst.write_text("\n".join(out) + "\n", "utf-8")
    return lst, y0


# ───────── 이름 자막 (영상 처음 몇 초, 왼쪽 아래) ─────────

CARD_START, CARD_END = 1.0, 8.0


def name_card_png(title: str, sub: str, color: tuple, w: int, h: int, out: Path) -> Path | None:
    """'대표기도 / 김철수 장로' 같은 이름 자막을 영상 크기의 투명 그림으로 만듭니다."""
    if not title:
        return None
    u = min(w, h)   # 세로 영상에서도 글씨가 너무 커지지 않게 짧은 쪽 기준
    tf, sf = fonts.weight("SemiBold", round(u * 0.044)), fonts.weight("Regular", round(u * 0.027))
    x = round(w * 0.06)
    bar = max(3, round(u * 0.004))
    gap = round(u * 0.018)
    th = round(u * 0.044 * 1.2)
    sh = round(u * 0.027 * 1.5) if sub else 0
    y = round(h * 0.82) - th - sh
    # 1) 왼쪽 아래를 은은하게 어둡게 (박스 대신 그라데이션이라 방송 자막처럼 자연스러움)
    shade = Image.new("L", (w, h), 0)
    sd = ImageDraw.Draw(shade)
    top, bot = y - round(u * 0.06), y + th + sh + round(u * 0.06)
    span = round(w * 0.55)
    for i in range(span):
        sd.line([(i, top), (i, bot)], fill=round(175 * (1 - i / span) ** 1.3))
    shade = shade.filter(ImageFilter.GaussianBlur(round(u * 0.03)))
    im = Image.new("RGBA", (w, h), (8, 12, 22, 0))
    im.putalpha(shade)
    # 2) 얇은 색 선 + 제목 + 작은 글씨
    d = ImageDraw.Draw(im)
    d.rectangle([x, y + round(u * 0.006), x + bar, y + th + sh - round(u * 0.004)], fill=(*color, 255))
    d.text((x + bar + gap, y), title, font=tf, fill=(255, 255, 255, 255))
    if sub:
        d.text((x + bar + gap, y + th), sub, font=sf, fill=(220, 225, 235, 255))
    im.save(out)
    return out


def _wrap(d, text: str, font, max_w: int) -> list:
    """글자 폭 기준으로 줄바꿈 (띄어쓰기 단위)."""
    lines, cur = [], ""
    for word in text.split():
        nxt = f"{cur} {word}".strip()
        if cur and d.textlength(nxt, font=font) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = nxt
    if cur:
        lines.append(cur)
    return lines


def quote_png(ref: str, text: str, w: int, h: int, out: Path) -> Path:
    """성경 구절: 박스 없이, 화면 아래를 영화처럼 은은하게 어둡게 하고 가운데에 구절과 장·절."""
    u = min(w, h)
    qf = fonts.weight("Medium", round(u * 0.042))
    rf = fonts.weight("Regular", round(u * 0.024))
    d0 = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines = _wrap(d0, text, qf, round(w * 0.7))[:3]
    lh = round(u * 0.042 * 1.5)
    gap = round(u * 0.028)
    rh = round(u * 0.024 * 1.4) if ref else 0
    block = lh * len(lines) + (gap + rh if ref else 0)
    bottom = round(h * 0.9)
    top = bottom - block
    # 1) 아래쪽 그라데이션 (글씨 위쪽부터 화면 끝까지 점점 진하게)
    g0 = max(0, top - round(h * 0.16))
    shade = Image.new("L", (w, h), 0)
    sd = ImageDraw.Draw(shade)
    for y in range(g0, h):
        t = (y - g0) / max(1, h - g0)
        sd.line([(0, y), (w, y)], fill=round(185 * min(1.0, t * 1.4) ** 1.6))
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    im.putalpha(shade)
    # 2) 구절 (가운데), 그 아래 장·절 (작게, 옅게, 양옆에 짧은 선)
    d = ImageDraw.Draw(im)
    y = top
    for l in lines:
        tw = d.textlength(l, font=qf)
        d.text(((w - tw) / 2, y), l, font=qf, fill=(255, 255, 255, 250))
        y += lh
    if ref:
        y += gap - round(u * 0.01)
        tw = d.textlength(ref, font=rf)
        cx = w / 2
        d.text((cx - tw / 2, y), ref, font=rf, fill=(225, 225, 225, 215))
        ly = y + round(u * 0.024 * 0.62)
        dash = round(u * 0.03)
        sp = round(u * 0.018)
        d.line([(cx - tw / 2 - sp - dash, ly), (cx - tw / 2 - sp, ly)], fill=(225, 225, 225, 150), width=max(1, u // 900))
        d.line([(cx + tw / 2 + sp, ly), (cx + tw / 2 + sp + dash, ly)], fill=(225, 225, 225, 150), width=max(1, u // 900))
    im.save(out)
    return out


LOUD = "loudnorm=I=-16:TP=-1.5:LRA=11"   # 영상마다 소리 크기를 유튜브에 맞게 고르게
LOUD_SHORTS = "loudnorm=I=-14:TP=-1.5:LRA=9"
# 음질 깔끔하게: 웅웅거림(저음 잡음)·바닥 잡음을 줄이고 말소리를 또렷하게
CLEAN = {
    "voice": "highpass=f=80,afftdn=nr=12:nf=-30:tn=1,"
             "equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1.2:g=2.5,"
             "acompressor=threshold=-20dB:ratio=2.5:attack=10:release=200",
    "music": "highpass=f=40",   # 찬양은 악기 소리가 다치지 않게 아주 낮은 잡음만
}


def _clean(kind) -> str:
    return CLEAN[kind] + "," if kind in CLEAN else ""
# 소리는 늘 48kHz 스테레오로 맞춤: 모노 44.1kHz를 그대로 AAC 192k로 만들면 ffmpeg가 멈추는 문제가 있고,
# 5.1채널 캠코더 소리도 유튜브용 스테레오로 바꿔야 함
AUDIO_OUT = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"


# ───────── 로고 ─────────

def paste_logo(canvas: Image.Image, im: Image.Image, x: int, y: int):
    """로고를 얹음. 흰 글씨 로고가 흰 벽 위에서도 보이게 은은한 그림자를 깔아 줌."""
    r = max(2, round(im.width * 0.012))
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", im.size, (0, 0, 0, 255)), (x + r // 2, y + r // 2), im.getchannel("A"))
    a = sh.getchannel("A").filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(r))
    sh.putalpha(a.point(lambda v: int(v * 0.75)))
    canvas.alpha_composite(sh)
    canvas.alpha_composite(im, (x, y))


def logo_frame(logo: Path, w: int, h: int, pos: str, ratio: float, opacity: float, out: Path,
               caption: str = "") -> Path | None:
    """영상과 같은 크기의 투명 그림에 로고를 모서리에 배치 (ffmpeg, 파이널컷 둘 다 이 그림을 씀).
    caption: 로고 바로 아래에 계속 작게 보일 글 (예: 설교 제목 · 본문). 참고한 교회 영상들의 방식."""
    if not logo.exists():
        return None
    im = Image.open(logo).convert("RGBA")
    lw = max(1, round(w * ratio))
    lh = max(1, round(im.height * lw / im.width))
    im = im.resize((lw, lh), Image.LANCZOS)
    if opacity < 1:
        im.putalpha(im.getchannel("A").point(lambda v: int(v * opacity)))
    m = round(h * 0.04)
    x = m if "left" in pos else w - lw - m
    y = m if "top" in pos else h - lh - m
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    paste_logo(canvas, im, x, y)
    if caption:
        u = min(w, h)
        f = fonts.regular(max(12, round(u * 0.024)))
        txt = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(txt)
        tw = d.textlength(caption, font=f)
        cx = x if "left" in pos else x + lw - tw
        cy = y + lh + round(u * 0.012) if "top" in pos else y - round(u * 0.045)
        # 흰 벽 위에서도 읽히게 글씨 뒤에 반투명 짙은 바탕
        px, py = round(u * 0.012), round(u * 0.006)
        bb = d.textbbox((cx, cy), caption, font=f)
        pill = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(pill).rounded_rectangle([bb[0] - px, bb[1] - py, bb[2] + px, bb[3] + py],
                                               radius=round(u * 0.008), fill=(15, 22, 38, 150))
        d.text((cx, cy), caption, font=f, fill=(255, 255, 255, int(245 * opacity)))
        canvas.alpha_composite(pill)
        canvas.alpha_composite(txt)
    canvas.save(out)
    return out


# ───────── 얼굴 쪽으로 살짝 확대 ─────────

_DET = None


def faces_in(f: Path) -> list:
    """그림 파일에서 정면 얼굴들을 찾아 [(가로 0~1, 세로 0~1, 넓이)]로 돌려줌. 얼굴 찾기가 안 되면 빈 목록."""
    global _DET
    try:
        import cv2
        if _DET is None:
            _DET = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    except (ImportError, AttributeError):
        return []
    img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR) if f.exists() else None  # 한글 경로도 읽힘
    if img is None:
        return []
    H, W = img.shape[:2]
    if W > 1920:
        img = cv2.resize(img, (1920, round(H * 1920 / W)))
        H, W = img.shape[:2]
    g = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    return [((x + w / 2) / W, (y + h / 2) / H, (w * h) / (W * H))
            for x, y, w, h in _DET.detectMultiScale(g, 1.1, 6, minSize=(W // 60, W // 60))
            if h < H * 0.4]   # 얼굴이 화면을 다 채울 만큼 크면 잘못 찾은 것


_EYE = None


def eyes_open(f: Path, face: tuple) -> int:
    """얼굴 위쪽 절반에서 뜬 눈의 수 (감은 눈은 거의 안 잡힘). face = (가로, 세로, 넓이) 비율."""
    global _EYE
    try:
        import cv2
        if _EYE is None:
            _EYE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye_tree_eyeglasses.xml")
    except (ImportError, AttributeError):
        return 0
    img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR) if f.exists() else None
    if img is None:
        return 0
    H, W = img.shape[:2]
    side = (face[2] * W * H) ** 0.5
    x0, y0 = int(face[0] * W - side / 2), int(face[1] * H - side / 2)
    roi = img[max(0, y0):max(0, y0) + int(side * 0.6), max(0, x0):max(0, x0) + int(side)]
    if roi.size == 0:
        return 0
    g = cv2.equalizeHist(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY))
    if g.shape[1] < 120:   # 너무 작으면 키워서 찾기
        r = 120 / g.shape[1]
        g = cv2.resize(g, (120, int(g.shape[0] * r)))
    return len(_EYE.detectMultiScale(g, 1.1, 5, minSize=(g.shape[1] // 8, g.shape[1] // 8)))


def face_center(video: Path, t0: float, t1: float, work: Path, key: str, n: int = 12) -> tuple | None:
    """구간에서 장면 몇 장을 뽑아 얼굴을 찾고, 가장 자주 나온 얼굴 위치(가로·세로 0~1)를 돌려줌. 못 찾으면 None."""
    pts = []
    d = work / f"얼굴_{hashlib.md5(key.encode()).hexdigest()[:8]}"
    d.mkdir(exist_ok=True)
    for i in range(n):
        t = t0 + (t1 - t0) * (i + 0.5) / n
        f = d / f"{i}.jpg"
        if not f.exists():
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                            "-frames:v", "1", "-vf", "scale=1920:-2", str(f)])
        # 주인공은 강대상(화면 가운데)에 선 사람: 가장자리에 선 다른 사람이나 아래쪽의 잘못 찾은 얼굴은 뺌
        pts += [p for p in faces_in(f) if abs(p[0] - 0.5) < 0.22 and p[1] < 0.55]
    if not pts:
        return None
    # 가로 위치를 칸(화면의 8%)으로 묶어서 가장 많이 나온 칸 = 이 순서의 주인공
    bins: dict = {}
    for p in pts:
        bins.setdefault(round(p[0] / 0.08), []).append(p)
    best = max(bins.values(), key=lambda b: (len(b), sum(p[2] for p in b)))
    xs, ys = sorted(p[0] for p in best), sorted(p[1] for p in best)
    return xs[len(xs) // 2], ys[len(ys) // 2]


def zoom_box(w: int, h: int, center: tuple | None, zoom: float) -> tuple | None:
    """확대할 네모 (가로, 세로, x, y). 얼굴이 가로 가운데, 세로 위쪽 40%쯤 오게. 화면 밖으로는 안 나감."""
    if zoom <= 1.0:
        return None
    cw, ch = round(w / zoom / 2) * 2, round(h / zoom / 2) * 2
    fx, fy = center if center else (0.5, 0.42)
    x = min(max(0, round(fx * w - cw / 2)), w - cw)
    y = min(max(0, round(fy * h - ch * 0.4)), h - ch)
    return cw, ch, x, y


# ───────── 인코딩 ─────────

def _encode(head: list, filt: str | None, vmap: str, amap: str, out: Path, height: int, cwd: Path, log,
            seconds: float = 3600):
    bitrate = "10M" if height >= 1440 else "8M" if height >= 1080 else "5M"
    encoders = [["-c:v", "h264_videotoolbox", "-b:v", bitrate, "-profile:v", "high"],
                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]]
    if sys.platform != "darwin":  # 맥이 아니면(윈도우 등) 엔비디아 그래픽카드 인코더를 먼저 시도
        encoders[0] = ["-c:v", "h264_nvenc", "-preset", "p5", "-b:v", bitrate, "-profile:v", "high"]
    tmp = out.with_suffix(".part.mp4")
    for i, enc in enumerate(encoders):
        cmd = list(head)
        if filt:
            cmd += ["-filter_complex", filt]
        cmd += ["-map", vmap, "-map", amap, *enc, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
        try:
            # 멈춤 방지: 영상 길이의 4배 + 10분이 지나도 안 끝나면 멈춘 것으로 봄
            r = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600 + 4 * seconds)
        except subprocess.TimeoutExpired:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"영상 만들기가 너무 오래 걸려서 멈췄어요: {out.name}") from None
        if r.returncode == 0:
            tmp.replace(out)
            return
        if i == 0:
            log("  (하드웨어 인코더가 안 돼서 일반 인코더로 다시 시도)")
    raise RuntimeError(f"영상 만들기 실패: {out.name}\n{r.stderr[-500:]}")


def snap_ranges(ranges: list, fps: float) -> list:
    """남길 구간을 영상 프레임 경계에 맞춤 (잘라도 소리와 화면이 어긋나지 않게)."""
    out = []
    for a, b in ranges:
        a2, b2 = round(a * fps) / fps, round(b * fps) / fps
        if out and a2 <= out[-1][1]:
            a2 = out[-1][1] + 1 / fps
        if b2 - a2 >= 0.3:
            out.append((a2, b2))
    return out


def _select_chain(ranges: list, t0: float, half: float, name: str) -> str:
    """뺄 틈마다 '그 틈 밖이면 남김' 조건을 10개씩 묶어 select 필터를 이어 붙임.

    식 하나에 조건을 100개 넘게 넣으면 ffmpeg가 실패하므로 나눠서 씁니다.
    프레임/소리 조각의 시작 시각 기준이고, 반 프레임 당겨서 경계 프레임이 두 번 들어가지 않게 합니다.
    """
    gaps = [(ranges[i][1], ranges[i + 1][0]) for i in range(len(ranges) - 1)]
    terms = [f"(lt(t\\,{g0 - t0 - half:.4f})+gte(t\\,{g1 - t0 - half:.4f}))" for g0, g1 in gaps]
    return ",".join(f"{name}='{'*'.join(terms[i:i + 10])}'" for i in range(0, len(terms), 10))


INTRO_SEC, XFADE_SEC, END_FADE_SEC = 3.5, 0.8, 1.2


def render_part(video: Path, ranges: list, out: Path, work: Path, vinfo: dict,
                cs_out: list | None, logo_png: Path | None, log,
                card_png: Path | None = None, loud: bool = False, box: tuple | None = None,
                quotes: list | None = None, intro_png: Path | None = None, end_fade: bool = False,
                clean: str | None = None):
    """ranges: 남길 구간들(원본 기준, 프레임에 맞춘 것). cs_out: 완성 영상 기준 자막. card_png: 이름 자막 그림.
    box: 확대할 네모(zoom_box). 자막·로고는 확대한 뒤에 얹어서 크기가 그대로.
    quotes: 완성 영상 기준 [(시작, 끝, 장·절, 구절)] — 그동안 넓은 화면으로 바꾸고 구절 박스를 띄움.
    intro_png: 맨 앞에 몇 초 보여 줄 제목 카드(썸네일). 검은 화면에서 밝아지고, 본 영상으로 부드럽게 넘어감.
    end_fade: 끝을 부드럽게 어둡게(소리도 함께 작아지게)."""
    if out.exists():
        return
    w, h = vinfo["width"], vinfo["height"]
    fps = vinfo["fps_num"] / vinfo["fps_den"]
    rate = f"{vinfo['fps_num']}/{vinfo['fps_den']}"
    audio = vinfo.get("has_audio", True)
    t0, t1 = ranges[0][0], ranges[-1][1]
    dur = sum(b - a_ for a_, b in ranges)
    head = ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{t0:.4f}", "-t", f"{t1 - t0:.4f}", "-i", str(video)]
    n_in = 1
    chain, v, a = [], "0:v", "0:a"
    if len(ranges) > 1:
        half = 0.5 / fps
        # 휴대폰 영상은 프레임 간격이 들쭉날쭉(VFR)해서, 먼저 일정한 간격으로 맞춘 뒤 잘라야 소리와 안 어긋남
        chain.append(f"[0:v]setpts=PTS-STARTPTS,fps={rate},{_select_chain(ranges, t0, half, 'select')},"
                     f"setpts=N/FRAME_RATE/TB[vc]")
        v = "vc"
        if audio:
            # 소리를 1ms 조각으로 나눠서 자르면 화면과 거의 똑같은 길이로 잘림
            sr = vinfo.get("audio_rate", 48000)
            chain.append(f"[0:a]asetpts=PTS-STARTPTS,asetnsamples=n={max(16, sr // 1000)}:p=0,"
                         f"{_select_chain(ranges, t0, half, 'aselect')},asetpts=N/SR/TB[ac]")
            a = "ac"
    if audio:
        fade_a = f",afade=t=out:st={max(0, dur - END_FADE_SEC):.3f}:d={END_FADE_SEC}" if end_fade else ""
        chain.append(f"[{a}]{_clean(clean)}{LOUD + ',' if loud else ''}{AUDIO_OUT}{fade_a}[af]")
        a = "af"
    if box:
        cw, ch, bx, by = box
        zoom = f"crop={cw}:{ch}:{bx}:{by},scale={w}:{h}:flags=lanczos,setsar=1"
        if quotes:
            # 평소엔 얼굴 쪽 확대, 성경 구절이 나오는 동안엔 넓은 화면 (카메라를 바꾼 것처럼)
            on = "+".join(f"between(t\\,{qa:.2f}\\,{qb:.2f})" for qa, qb, _, _ in quotes)
            chain.append(f"[{v}]split=2[z0][w0]")
            chain.append(f"[z0]{zoom}[z1]")
            chain.append(f"[w0]setsar=1[w1]")
            chain.append(f"[z1][w1]overlay=0:0:enable='{on}'[vz]")
        else:
            chain.append(f"[{v}]{zoom}[vz]")
        v = "vz"
    if False and (cs_out or quotes) and has_subtitle_filter():   # 맥마다 ffmpeg 자막 기능이 달라서 쓰지 않음
        ass = work / f"자막_{hashlib.md5(out.stem.encode()).hexdigest()[:10]}.ass"  # 제목의 쉼표·따옴표가 필터를 깨지 않게
        u = min(w, h)   # 세로 영상에서도 글씨가 너무 커지지 않게 짧은 쪽 기준
        # 참고한 교회 영상처럼 너무 크지 않게, 얇은 테두리 + 옅은 그림자
        write_ass(cs_out or [], ass, w, h, round(u * 0.042), round(h * 0.07), max(2, round(u * 0.0035)),
                  quotes=quotes)
        chain.append(f"[{v}]subtitles={ass.name}:fontsdir={FONTS_DIR}[vs]")
        v = "vs"
    elif cs_out:   # 자막은 항상 그림으로 그려서 올림 (맥의 ffmpeg 기능과 상관없이 똑같이 나오게)
        u = min(w, h)
        st = sub_track(cs_out, w, h, round(u * 0.042), max(2, round(u * 0.0035)), work, out.stem,
                       margin_v=round(h * 0.07), quotes=quotes)
        log(f"  자막 {len(cs_out)}줄 넣음" if st else "  자막 없음 (넣을 말이 없어요)")
        if st:
            head += ["-f", "concat", "-safe", "0", "-i", str(st[0])]
            chain.append(f"[{n_in}:v]format=rgba[sb]")
            chain.append(f"[{v}][sb]overlay=0:{st[1]}:eof_action=pass[vs]")
            n_in += 1
            v = "vs"
    for k, (qa, qb, ref, text) in enumerate(quotes or []):
        # 성경 구절 박스: 천천히 나타났다 사라짐
        qd = qb - qa
        png = quote_png(ref, text, w, h, work / f"구절_{hashlib.md5((out.stem + str(k)).encode()).hexdigest()[:8]}.png")
        head += ["-loop", "1", "-framerate", rate, "-t", f"{qd:.2f}", "-i", str(png)]
        chain.append(f"[{n_in}:v]format=rgba,fade=t=in:st=0:d=0.45:alpha=1,"
                     f"fade=t=out:st={max(0, qd - 0.45):.2f}:d=0.45:alpha=1,setpts=PTS+{qa:.3f}/TB[q{k}]")
        chain.append(f"[{v}][q{k}]overlay=0:0:eof_action=pass[vq{k}]")
        n_in += 1
        v = f"vq{k}"
    if logo_png:
        head += ["-i", str(logo_png)]
        chain.append(f"[{v}][{n_in}:v]overlay=0:0[vl]")
        n_in += 1
        v = "vl"
    if card_png:
        head += ["-loop", "1", "-framerate", rate, "-t", f"{CARD_END + 0.5:.1f}", "-i", str(card_png)]
        chain.append(f"[{n_in}:v]format=rgba,fade=t=in:st={CARD_START}:d=0.5:alpha=1,"
                     f"fade=t=out:st={CARD_END - 0.5}:d=0.5:alpha=1[nc]")
        chain.append(f"[{v}][nc]overlay=0:0:eof_action=pass[vn]")
        n_in += 1
        v = "vn"
    if end_fade:
        chain.append(f"[{v}]fade=t=out:st={max(0, dur - END_FADE_SEC):.3f}:d={END_FADE_SEC}[ve]")
        v = "ve"
    extra = 0.0
    if intro_png and intro_png.exists():
        # 제목 카드 → (부드러운 전환) → 본 영상
        head += ["-loop", "1", "-framerate", rate, "-t", f"{INTRO_SEC}", "-i", str(intro_png)]
        chain.append(f"[{n_in}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
                     f"format=yuv420p,fade=t=in:st=0:d=0.6,fps={rate},settb=AVTB[ci]")
        chain.append(f"[{v}]fps={rate},format=yuv420p,settb=AVTB[vm]")
        chain.append(f"[ci][vm]xfade=transition=fade:duration={XFADE_SEC}:offset={INTRO_SEC - XFADE_SEC}[vx]")
        n_in += 1
        v = "vx"
        if audio:
            chain.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{INTRO_SEC},{AUDIO_OUT}[sa]")
            chain.append(f"[sa][{a}]acrossfade=d={XFADE_SEC}:c1=tri:c2=tri[ax]")
            a = "ax"
        extra = INTRO_SEC
    lab = lambda x: f"[{x}]" if ":" not in x else x  # noqa: E731
    _encode(head, ";".join(chain) or None, lab(v), lab(a) if a != "0:a" else "0:a?", out, h, work, log,
            dur + extra)


# ───────── 쇼츠 ─────────

# 쇼츠 화면 배치 (1080x1920, 검은 바탕): 로고 → 작은 출처 줄 → 큰 제목 → 영상(4:3) → 큰 자막
SH_W, SH_H = 1080, 1920
SH_VIDEO_Y, SH_VIDEO_H = 600, 960
SH_ZOOM = 2.0   # 원본 높이의 절반만 잘라 씀 = 상반신이 크게 (4K 영상이면 화질도 충분)
HOOK_COLOR = (255, 214, 90)


def shorts_overlay(hook: str, logo: Path, church: str, out: Path, top: str = ""):
    """쇼츠 위에 얹는 그림: 왼쪽 위 로고, 출처 줄(날짜·설교 제목), 큰 제목 2줄(첫 줄 강조색)."""
    W = SH_W
    im = Image.new("RGBA", (W, SH_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if logo.exists():   # 로고는 다른 영상처럼 왼쪽 위
        lg = Image.open(logo).convert("RGBA")
        lh = 96
        lg = lg.resize((max(1, round(lg.width * lh / lg.height)), lh), Image.LANCZOS)
        if lg.width > 420:
            lg = lg.resize((420, max(1, round(lg.height * 420 / lg.width))), Image.LANCZOS)
        paste_logo(im, lg, 56, 64)
    lines = [l.strip() for l in hook.replace("\\n", "\n").split("\n") if l.strip()][:2] or [church or " "]
    size = 92
    font = fonts.bold(size)
    while size > 56 and max(d.textlength(l, font=font) for l in lines) > W - 110:
        size -= 2
        font = fonts.bold(size)
    gap = round(size * 1.22)
    y = SH_VIDEO_Y - 40 - gap * len(lines)
    if top:
        tf = fonts.regular(34)
        while d.textlength(top, font=tf) > W - 110 and len(top) > 10:
            top = top[:-2] + "…" if not top.endswith("…") else top[:-3] + "…"
        tw = d.textlength(top, font=tf)
        d.text(((W - tw) / 2, y - 62), top, font=tf, fill=(175, 175, 175))
    for k, l in enumerate(lines):
        tw = d.textlength(l, font=font)
        d.text(((W - tw) / 2, y), l, font=font, fill=HOOK_COLOR if k == 0 and len(lines) > 1 else "white")
        y += gap
    im.save(out)


def render_short(video: Path, t0: float, t1: float, out: Path, work: Path,
                 cs_out: list | None, overlay_png: Path, log, loud: bool = False, audio: bool = True,
                 face: tuple | None = None, clean: str | None = None):
    """face: 얼굴 위치(가로·세로 0~1). 있으면 얼굴 쪽으로 확대해서 잘라 씀."""
    if out.exists():
        return
    fx, fy = face if face else (0.5, 0.3)
    head = ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{t0:.2f}", "-t", f"{t1 - t0:.2f}", "-i", str(video), "-i", str(overlay_png)]
    z = SH_ZOOM
    chain = [
        f"[0:v]crop=w='min(iw,ih/{z}*{SH_W / SH_VIDEO_H:.4f})':h='ih/{z}'"
        f":x='max(0,min(iw-ow,{fx:.4f}*iw-ow/2))':y='max(0,min(ih-oh,{fy:.4f}*ih-oh*0.3))',"
        f"scale={SH_W}:{SH_VIDEO_H}:flags=lanczos,setsar=1,"
        f"pad={SH_W}:{SH_H}:0:{SH_VIDEO_Y}:black[base]",
        "[base][1:v]overlay=0:0[t]",
    ]
    v = "t"
    if not cs_out:
        log("  쇼츠 자막 없음 (자막 켜기가 꺼져 있거나 그 부분에 알아들은 말이 없어요)")
    if False and cs_out and has_subtitle_filter():   # 맥마다 ffmpeg 자막 기능이 달라서 쓰지 않음
        ass = work / f"자막_{hashlib.md5(out.stem.encode()).hexdigest()[:10]}.ass"  # 제목의 쉼표·따옴표가 필터를 깨지 않게
        # 영상 바로 아래에 큰 자막
        write_ass(cs_out, ass, SH_W, SH_H, 80, SH_H - SH_VIDEO_Y - SH_VIDEO_H - 260, 4, align=8,
                  top=SH_VIDEO_Y + SH_VIDEO_H + 50)
        chain.append(f"[t]subtitles={ass.name}:fontsdir={FONTS_DIR}[v]")
        v = "v"
    elif cs_out:   # 자막은 항상 그림으로 그려서 올림 (맥의 ffmpeg 기능과 상관없이 똑같이 나오게)
        st = sub_track(cs_out, SH_W, SH_H, 80, 4, work, out.stem, align=8, top=SH_VIDEO_Y + SH_VIDEO_H + 50)
        log(f"  쇼츠 자막 {len(cs_out)}줄 넣음" if st else "  쇼츠 자막 없음 (넣을 말이 없어요)")
        if st:
            head += ["-f", "concat", "-safe", "0", "-i", str(st[0])]
            chain.append("[2:v]format=rgba[sb]")
            chain.append(f"[t][sb]overlay=0:{st[1]}:eof_action=pass[v]")
            v = "v"
    amap = "0:a?"
    if audio:
        chain.append(f"[0:a]{_clean(clean)}{LOUD_SHORTS + ',' if loud else ''}{AUDIO_OUT}[af]")
        amap = "[af]"
    _encode(head, ";".join(chain), f"[{v}]", amap, out, 1920, work, log, t1 - t0)
