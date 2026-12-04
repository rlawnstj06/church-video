"""4단계: 썸네일 만들기 (1280x720 JPG)."""
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from app import fonts

W, H = 1280, 720
COLORS = {"찬양": (126, 87, 194), "기도": (41, 121, 255), "말씀암송": (46, 160, 90), "설교": (214, 150, 30),
          "전체예배": (200, 60, 60), "특송": (190, 80, 150), "광고": (90, 110, 130), "축도": (150, 110, 40)}


def _grab(video: Path, t: float, out: Path) -> Image.Image | None:
    r = subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                        "-frames:v", "1", "-q:v", "2", str(out)])
    if r.returncode != 0 or not out.exists():
        return None
    return Image.open(out).convert("RGB")


def _score(im: Image.Image) -> float:
    g = np.asarray(im.convert("L").resize((320, 180)), dtype=np.float32)
    sharp = np.abs(np.diff(g, axis=0)).mean() + np.abs(np.diff(g, axis=1)).mean()
    bright = g.mean()
    penalty = 0.3 if bright < 40 or bright > 220 else 1.0
    return sharp * penalty


def best_frame(video: Path, t0: float, t1: float, work: Path, tag: str, n: int = 24,
               target: tuple | None = None) -> tuple:
    """썸네일에 쓸 장면과 그 장면의 얼굴 위치. 얼굴이 정면으로 크게 보이는 선명한 장면을 고름."""
    from app import render
    best, best_s, best_face = None, -1.0, None
    for i in range(n):
        t = t0 + (t1 - t0) * (0.08 + 0.84 * i / max(1, n - 1))
        f = work / f"frame_{tag}_{i}.jpg"
        im = _grab(video, t, f)
        if im is None:
            continue
        faces = render.faces_in(f)
        if target:   # 이 순서의 주인공(영상에서 가장 자주 나온 얼굴) 근처의 얼굴만 — 옆 사람이 나오지 않게
            faces = [p for p in faces if abs(p[0] - target[0]) < 0.1]
        face = max(faces, key=lambda p: p[2]) if faces else None
        # 눈을 뜨고 정면을 본 얼굴을 가장 우대, 그다음 얼굴이 보이는 장면, 그다음 선명도
        eyes = render.eyes_open(f, face) if face else 0
        s = _score(im) * ((3.0 + min(face[2] * 400, 2.0)) * (2.5 if eyes >= 2 else 1.3 if eyes == 1 else 1.0)
                          if face else 1.0)
        if s > best_s:
            best, best_s, best_face = im, s, face
    if best is None:
        return Image.new("RGB", (W, H), (30, 30, 40)), None
    if best_face:
        return best, (best_face[0], best_face[1])
    return best, target[:2] if target else None   # 얼굴을 못 찾아도 주인공이 서 있던 자리를 기준으로


def frame_at(video: Path, t: float, work: Path, tag: str, target: tuple | None = None) -> tuple:
    """정해진 시각의 장면과 그 장면의 얼굴 위치 (사람이 고른 썸네일 장면)."""
    from app import render
    f = work / f"frame_{tag}_pick.jpg"
    im = _grab(video, t, f)
    if im is None:
        return Image.new("RGB", (W, H), (30, 30, 40)), None
    faces = render.faces_in(f)
    if target:
        faces = [p for p in faces if abs(p[0] - target[0]) < 0.1] or faces
    face = max(faces, key=lambda p: p[2]) if faces else None
    return im, (face[0], face[1]) if face else (target[:2] if target else None)


def _cover(im: Image.Image, w: int = W, h: int = H) -> Image.Image:
    r = max(w / im.width, h / im.height)
    im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


# 바탕색(짙은 남색)과 순서별 강조색 — 참고한 교회 썸네일처럼 차분한 색 한두 개만 씀
BG = (16, 24, 42)
ACCENT = {"찬양": (190, 160, 255), "기도": (140, 190, 255), "말씀암송": (140, 220, 170), "설교": (255, 205, 110),
          "전체예배": (255, 205, 110), "특송": (240, 160, 210), "광고": (180, 200, 220), "축도": (255, 205, 110)}


def _person_crop(frame: Image.Image, face: tuple | None, w: int, h: int) -> Image.Image:
    """얼굴을 중심으로 상반신이 크게 나오게 잘라냄 (오른쪽 사진 칸에 들어갈 크기)."""
    if face:   # 얼굴을 위쪽 1/3쯤에 두고 상반신이 꽉 차게
        fx, fy = face
        ch = frame.height / 2.1
    else:      # 얼굴을 못 찾으면 덜 확대하고 위쪽을 살림 (머리가 잘리지 않게)
        fx, fy = 0.5, 0.3
        ch = frame.height / 1.3
    cw = ch * w / h
    cx, cy = fx * frame.width, fy * frame.height
    x0 = min(max(0, cx - cw / 2), frame.width - cw)
    y0 = min(max(0, cy - ch * 0.38), frame.height - ch)
    return frame.crop((round(x0), round(y0), round(x0 + cw), round(y0 + ch))).resize((w, h), Image.LANCZOS)


def _fit(d, lines, font_fn, size, max_w, min_size):
    f = font_fn(size)
    while size > min_size and max(d.textlength(l, font=f) for l in lines) > max_w:
        size -= 2
        f = font_fn(size)
    return f, size


def make(frame: Image.Image, part_type: str, top: str, headline: str, info: list,
         logo: Path, out: Path, face: tuple | None = None):
    """top: 위 작은 줄(날짜·예배), headline: 큰 제목(최대 2줄), info: 아래 작은 줄들(본문, 설교자 등)."""
    # 1) 바탕: 같은 장면을 크게 흐리게 + 짙은 남색을 덮어 은은한 질감
    bg = _cover(frame).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", (W, H), BG), 0.82).convert("RGBA")

    # 2) 오른쪽: 얼굴 쪽으로 확대한 인물 사진, 왼쪽 가장자리는 바탕으로 부드럽게 녹임
    pw = 760
    person = ImageEnhance.Color(_person_crop(frame, face, pw, H)).enhance(0.9)
    mask = Image.new("L", (pw, H), 255)
    md = ImageDraw.Draw(mask)
    fade = 300
    for x in range(fade):
        md.line([(x, 0), (x, H)], fill=round(255 * (x / fade) ** 1.6))
    bg.paste(person, (W - pw, 0), mask)
    # 아래쪽도 살짝 어둡게 (글씨·로고 자리)
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for y in range(H // 2, H):
        sd.line([(0, y), (W, y)], fill=(*BG, round(120 * ((y - H / 2) / (H / 2)) ** 2)))
    im = Image.alpha_composite(bg, shade)

    # 3) 글씨 (외곽선 없이, 아주 옅은 그림자만)
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(txt)
    x0, max_w = 72, 640
    lines = [l.strip() for l in headline.replace("\\n", "\n").split("\n") if l.strip()][:2] or [part_type]
    hf, size = _fit(d, lines, fonts.bold, 104, max_w, 60)
    tf = fonts.bold(32)
    inf = fonts.regular(32)
    gap = round(size * 1.2)
    block = 32 + 30 + gap * len(lines) + 26 + 46 * len(info)
    y = max(70, (H - block) // 2 - 10)
    accent = ACCENT.get(part_type, (255, 205, 110))
    d.text((x0, y), top, font=tf, fill=(*accent, 255))
    y += 32 + 30
    for l in lines:
        d.text((x0 - 3, y), l, font=hf, fill=(255, 255, 255, 255))
        y += gap
    y += 34 - (gap - size)
    for k, l in enumerate(info):
        d.text((x0, y), l, font=inf, fill=(225, 230, 240, 255) if k == 0 else (190, 198, 212, 255))
        y += 46
    sh = txt.getchannel("A").filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.55))
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.putalpha(sh)
    im = Image.alpha_composite(Image.alpha_composite(im, shadow), txt)

    # 4) 로고: 왼쪽 아래 작게
    if logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lh = 58
        lg = lg.resize((max(1, round(lg.width * lh / lg.height)), lh), Image.LANCZOS)
        im.alpha_composite(lg, (x0, H - lh - 48))

    im.convert("RGB").save(out, "JPEG", quality=92)


# ── 썸네일 후보 고르기: 눈을 뜨고, 웃지 않고, 입을 다물고, 정면을 본 장면 ──
_LMK = None


def _landmarker():
    """얼굴 표정 읽기 (눈 감음·미소·입 벌림 정도). 부품이 없으면 None."""
    global _LMK
    if _LMK is None:
        try:
            from mediapipe.tasks.python import BaseOptions, vision
            model = Path(__file__).resolve().parent.parent / "assets" / "models" / "face_landmarker.task"
            _LMK = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)), output_face_blendshapes=True, num_faces=1))
        except Exception:  # noqa: BLE001
            _LMK = False
    return _LMK or None


def _expression(f: Path) -> dict | None:
    lm = _landmarker()
    if lm is None:
        return None
    import mediapipe as mp
    r = lm.detect(mp.Image.create_from_file(str(f)))
    if not r.face_blendshapes:
        return {}
    b = {c.category_name: c.score for c in r.face_blendshapes[0]}
    p = r.face_landmarks[0]
    cx = (p[33].x + p[263].x) / 2
    return {"blink": max(b["eyeBlinkLeft"], b["eyeBlinkRight"]), "jaw": b["jawOpen"],
            "smile": (b["mouthSmileLeft"] + b["mouthSmileRight"]) / 2,
            "yaw": abs(p[1].x - cx) / max(1e-6, abs(p[263].x - p[33].x))}


def candidates(video: Path, t0: float, t1: float, work: Path, tag: str, size: tuple,
               target: tuple | None = None, n: int = 8) -> list:
    """이 순서에서 썸네일로 쓸 만한 장면 시각 n개 (좋은 순). size = 영상 (가로, 세로)."""
    from app import render
    d = work / f"후보장면_{tag}"
    if d.exists():
        for f in d.glob("*.jpg"):
            f.unlink()
    d.mkdir(parents=True, exist_ok=True)
    step = max(2.0, (t1 - t0) / 300)   # 많아야 300장
    vw, vh = size
    if target:   # 얼굴 주변만 잘라서 봄 (빠르고 표정도 잘 읽힘)
        side = int(min(vw, vh) * 0.45) // 2 * 2
        x = int(min(max(0, target[0] * vw - side / 2), vw - side))
        y = int(min(max(0, target[1] * vh - side / 2), vh - side))
        vf = f"fps=1/{step:.3f},crop={side}:{side}:{x}:{y},scale=640:640"
    else:
        vf = f"fps=1/{step:.3f},scale=1280:-2"
    # 키프레임만 풀어서 빠르게 (4K 40분 설교도 1~2분)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-skip_frame", "nokey", "-ss", f"{t0:.2f}",
                    "-t", f"{t1 - t0:.2f}", "-i", str(video), "-vf", vf, "-fps_mode", "vfr", "-q:v", "3",
                    str(d / "c_%05d.jpg")])
    scored = []
    for f in sorted(d.glob("c_*.jpg")):
        t = t0 + (int(f.stem[2:]) - 1) * step
        e = _expression(f)
        if e is None:   # 표정 읽기 부품이 없으면 예전 방식 (얼굴 크기·뜬 눈·선명도)
            faces = render.faces_in(f)
            face = max(faces, key=lambda p: p[2]) if faces else None
            eyes = render.eyes_open(f, face) if face else 0
            s = _score(Image.open(f)) * (2.0 if eyes >= 2 else 1.0) * (1.5 if face else 0.5)
        elif not e:
            continue
        else:
            s = 3 * (1 - e["blink"]) - 2 * e["smile"] - 1.5 * e["jaw"] - 4 * e["yaw"]
        scored.append((s, t))
    scored.sort(reverse=True)
    pick = []
    for s, t in scored:
        if all(abs(t - u) > max(15.0, (t1 - t0) / 40) for u in pick):
            pick.append(t)
        if len(pick) >= n:
            break
    return pick
