"""파이널컷 프로(다빈치 리졸브도 가져오기 가능) 프로젝트 파일 만들기.

순서마다 프로젝트(타임라인)를 하나씩 만들고, 그 안에:
  - 컷편집한 조각들이 타임라인에 차례로 놓이고
  - 로고(위 레이어)와 자막(한국어 캡션)이 붙어 있습니다.
파이널컷에서 열어 확인·수정한 뒤 '공유 → 파일 내보내기'만 하면 됩니다.
"""
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr


class Clock:
    """초 → 파이널컷 시간 표기 (프레임 단위로 맞춤)."""

    def __init__(self, fps_num: int, fps_den: int):
        self.num, self.den = fps_num, fps_den

    def frames(self, sec: float) -> int:
        return int(round(sec * self.num / self.den))

    def f(self, frames: int) -> str:
        return "0s" if frames == 0 else f"{frames * self.den}/{self.num}s"

    def t(self, sec: float) -> str:
        return self.f(self.frames(sec))

    @property
    def frame_duration(self) -> str:
        return f"{self.den}/{self.num}s"


# 파이널컷이 받는 표준 프레임 수: (초당 프레임, 이름 꼬리, 분자, 분모) — 파이널컷 표기 그대로
STD_RATES = [(23.976, "2398", 24000, 1001), (24, "24", 2400, 100), (25, "25", 2500, 100),
             (29.97, "2997", 30000, 1001), (30, "30", 3000, 100), (50, "50", 5000, 100),
             (59.94, "5994", 60000, 1001), (60, "60", 6000, 100)]


def std_format(fps_num: int, fps_den: int, w: int, h: int) -> tuple:
    """영상의 프레임 수를 가장 가까운 표준 값으로 맞춤. (분자, 분모, 형식 이름 또는 None)"""
    fps = fps_num / fps_den if fps_den else 30
    rate, tail, num, den = min(STD_RATES, key=lambda r: abs(r[0] - fps))
    name = None
    if w > h and h in (720, 1080, 2160) and (w, h) in ((1280, 720), (1920, 1080), (3840, 2160)):
        name = f"FFVideoFormat{h}p{tail}"
    return num, den, name


def _url(p: Path) -> str:
    return "file://" + quote(str(p.resolve()))


def _audio_fix(kind, channels: int, isolation: bool) -> str:
    """파이널컷 '오디오 향상' 설정. 찬양은 소리 크기만, 말하는 순서는 잡음 제거·목소리 또렷하게까지."""
    if not kind:
        return ""
    src = ", ".join(str(i + 1) for i in range(max(1, min(channels, 2))))
    if kind == "music":
        inner = '<adjust-loudness amount="20" uniformity="10"/>'
    else:
        inner = ('<adjust-loudness amount="35" uniformity="25"/><adjust-noiseReduction amount="35"/>'
                 '<adjust-humReduction frequency="60"/><adjust-EQ mode="voice_enhance"/>')
        if isolation:
            inner += '<adjust-voiceIsolation amount="50"/>'
    return f'        <audio-channel-source srcCh="{src}" role="dialogue">{inner}</audio-channel-source>'


def _transform(box, w: int, h: int) -> str:
    """얼굴 쪽 확대(zoom_box 네모)를 파이널컷 '변형' 값으로. 위치 단위는 화면 높이의 %, 위쪽이 +."""
    if not box:
        return ""
    cw, ch, bx, by = box
    z = w / cw
    dx = -z * (bx + cw / 2 - w / 2) / h * 100
    dy = z * (by + ch / 2 - h / 2) / h * 100
    return f'        <adjust-transform position="{dx:.3f} {dy:.3f}" scale="{z:.4f} {z:.4f}"/>'


# 파이널컷 기본 효과 (파이널컷에 들어 있는 것)
BASIC_TITLE = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"
CROSS_DISSOLVE = "FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265"
TITLE_POS_KEY = "9999/999166631/999166633/1/100/101"
INTRO_SEC, XFADE_SEC, END_FADE_SEC = 3.5, 0.8, 1.2   # render.py와 같은 값


def _title_style(sid: str) -> str:
    """완성 영상 자막과 같은 모양: 프리텐다드, 흰 글씨, 얇은 검은 테두리, 은은한 그림자, 아래 가운데."""
    return (f'<text-style-def id="{sid}"><text-style font="Pretendard" fontSize="46" fontFace="SemiBold" '
            f'fontColor="1 1 1 1" strokeColor="0 0 0 0.75" strokeWidth="2" shadowColor="0 0 0 0.6" '
            f'shadowOffset="3 315" shadowBlurRadius="8" alignment="center"/></text-style-def>')


def _pieces(ranges: list, quotes: list, ck) -> list:
    """남길 구간을 성경 구절 시간 경계에서 더 나눔. [(원본 시작 프레임, 원본 끝 프레임, 완성 기준 시작 프레임, 넓은 화면?)]"""
    qf = [(ck.frames(qa), ck.frames(qb)) for qa, qb, _ in quotes]
    out, pos = [], 0
    for a, b in ranges:
        fa, fb = ck.frames(a), ck.frames(b)
        if fb - fa < 2:
            continue
        cuts_ = sorted({x - pos + fa for q in qf for x in q if fa < x - pos + fa < fb})
        edges = [fa] + cuts_ + [fb]
        for s, e in zip(edges, edges[1:]):
            o = pos + s - fa
            wide = any(qa <= o < qb for qa, qb in qf)
            out.append((s, e, o, wide))
        pos += fb - fa
    return out


def build(projects: list, video: Path, vinfo: dict, logo_png: Path | None, event_name: str, out: Path,
          voice_isolation: bool = False, rich: bool = True, library: Path | None = None):
    """projects: [{"name", "ranges": [(시작, 끝)] 원본 기준 초, "cues": [(시작, 끝, 글)] 원본 기준,
                   "card": 이름 자막 그림, "clean", "box": 얼굴 확대 네모,
                   "quotes": [(시작, 끝, 구절 그림)] 완성 기준 초, "intro": 제목 카드 그림, "fade": 끝 어둡게}]
    rich=False: 예비 파일 — 파이널컷 기본 효과(제목·전환)를 쓰지 않고 자막은 캡션으로."""
    w, h = vinfo["width"], vinfo["height"]
    fnum, fden, fname = std_format(vinfo["fps_num"], vinfo["fps_den"], w, h)
    ck = Clock(fnum, fden)
    ar = vinfo.get("audio_rate", 48000)
    seq_rate = {44100: "44.1k", 48000: "48k", 96000: "96k"}.get(ar, "48k")
    has_audio = vinfo.get("has_audio", True)
    X = []
    ver = "1.11" if voice_isolation else "1.10"
    X.append(f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="{ver}">\n<resources>')
    nm = f' name="{fname}"' if fname else ""
    X.append(f'  <format id="r1"{nm} frameDuration="{ck.frame_duration}" width="{w}" height="{h}" '
             f'colorSpace="1-1-1 (Rec. 709)"/>')
    X.append(f'  <asset id="r2" name={quoteattr(video.stem)} start="0s" duration="{ck.t(vinfo["duration"])}" '
             f'hasVideo="1" videoSources="1" format="r1" hasAudio="1" audioSources="1" '
             f'audioChannels="{vinfo.get("audio_channels", 2)}" audioRate="{ar}">\n'
             f'    <media-rep kind="original-media" src={quoteattr(_url(video))}/>\n  </asset>')
    X.append(f'  <format id="r3" name="FFVideoFormatRateUndefined" width="{w}" height="{h}"/>')
    if rich:
        X.append(f'  <effect id="rt" name="Basic Title" uid="{BASIC_TITLE}"/>')
        X.append(f'  <effect id="rx" name="Cross Dissolve" uid="{CROSS_DISSOLVE}"/>')
    stills = {}   # 그림 파일 → 자원 아이디

    def still(png, name):
        key = str(png)
        if key not in stills:
            rid = f"ri{len(stills)}"
            stills[key] = rid
            X.append(f'  <asset id="{rid}" name={quoteattr(name)} start="0s" duration="0s" hasVideo="1" '
                     f'videoSources="1" format="r3">\n'
                     f'    <media-rep kind="original-media" src={quoteattr(_url(Path(png)))}/>\n  </asset>')
        return stills[key]

    logo_id = still(logo_png, "로고") if logo_png else None
    body_X = []
    ts = 0  # text-style 아이디 번호 (문서 전체에서 겹치면 안 됨)
    for n, pr in enumerate(projects):
        quotes = [q for q in (pr.get("quotes") or []) if rich] if rich else []
        intro = pr.get("intro") if rich and pr.get("intro") and Path(pr["intro"]).exists() else None
        fade = bool(rich and pr.get("fade"))
        card_id = still(pr["card"], "이름자막") if pr.get("card") else None
        q_ids = [(ck.frames(qa), ck.frames(qb), still(png, f"성경구절{k + 1}")) for k, (qa, qb, png) in enumerate(quotes)]
        intro_id = still(intro, "제목카드") if intro else None
        cues = sorted(pr.get("cues") or [])
        fx = ck.frames(XFADE_SEC)
        base = ck.frames(INTRO_SEC) if intro_id else 0   # 제목 카드 뒤에 본 영상
        spine = []
        if intro_id:
            spine.append(f'      <video ref="{intro_id}" offset="0s" name="제목 카드" duration="{ck.f(base)}"/>')
            spine.append(f'      <transition name="Cross Dissolve" offset="{ck.f(base - fx // 2)}" duration="{ck.f(fx)}">'
                         f'<filter-video ref="rx" name="Cross Dissolve"/></transition>')
        pcs = _pieces(pr["ranges"], [(qa / ck.num * ck.den, qb / ck.num * ck.den, None) for qa, qb, _ in q_ids], ck) \
            if q_ids else _pieces(pr["ranges"], [], ck)
        total = sum(e - s for s, e, _, _ in pcs)
        for i, (fa, fb, o, wide) in enumerate(pcs):
            inner = []
            if not wide:   # 성경 구절이 나오는 동안은 넓은 화면 (카메라를 바꾼 것처럼)
                tf = _transform(pr.get("box"), w, h)
                if tf:
                    inner.append(tf)
            if logo_id:
                inner.append(f'        <video ref="{logo_id}" lane="1" offset="{ck.f(fa)}" name="로고" duration="{ck.f(fb - fa)}"/>')
            if card_id and i == 0:  # 이름 자막: 본 영상 1초~8초
                cs_, ce_ = fa + ck.frames(1.0), min(fb, fa + ck.frames(8.0))
                if ce_ - cs_ > ck.frames(1.0):
                    inner.append(f'        <video ref="{card_id}" lane="3" offset="{ck.f(cs_)}" name="이름자막" '
                                 f'duration="{ck.f(ce_ - cs_)}"/>')
            for qa, qb, qid in q_ids:   # 성경 구절 그림: 시작하는 조각에 붙임
                if o <= qa < o + (fb - fa):
                    inner.append(f'        <video ref="{qid}" lane="4" offset="{ck.f(fa + qa - o)}" name="성경 구절" '
                                 f'duration="{ck.f(qb - qa)}"/>')
            last_end = fa
            for s, e, text in cues:
                fs, fe = max(ck.frames(s), fa, last_end), min(ck.frames(e), fb)
                if fe - fs < 3:
                    continue
                os_, oe_ = o + fs - fa, o + fe - fa
                if any(os_ < qb and qa < oe_ for qa, qb, _ in q_ids):   # 구절 박스가 뜨는 동안은 자막 숨김
                    continue
                ts += 1
                if rich:
                    inner.append(
                        f'        <title ref="rt" lane="2" offset="{ck.f(fs)}" name={quoteattr(text[:30])} duration="{ck.f(fe - fs)}">\n'
                        f'          <param name="Position" key="{TITLE_POS_KEY}" value="0 -400"/>\n'
                        f'          <text><text-style ref="ts{ts}">{escape(text)}</text-style></text>\n'
                        f'          {_title_style(f"ts{ts}")}\n'
                        f'        </title>')
                else:
                    inner.append(
                        f'        <caption lane="2" offset="{ck.f(fs)}" name={quoteattr(text[:30])} duration="{ck.f(fe - fs)}" '
                        f'role="iTT?captionFormat=ITT.ko">\n'
                        f'          <text placement="bottom"><text-style ref="ts{ts}">{escape(text)}</text-style></text>\n'
                        f'          <text-style-def id="ts{ts}"><text-style font=".AppleSystemUIFont" fontSize="13" '
                        f'fontFace="Regular" fontColor="1 1 1 1" backgroundColor="0 0 0 1"/></text-style-def>\n'
                        f'        </caption>')
                last_end = fe
            fix = _audio_fix(pr.get("clean"), vinfo.get("audio_channels", 2), voice_isolation)
            if fix and has_audio:   # 순서 규칙: 위 레이어·자막 다음, 필터 앞
                inner.append(fix)
            body = ("\n" + "\n".join(inner) + "\n      ") if inner else ""
            spine.append(f'      <asset-clip ref="r2" offset="{ck.f(base + o)}" name={quoteattr(pr["name"])} '
                         f'start="{ck.f(fa)}" duration="{ck.f(fb - fa)}" format="r1" tcFormat="NDF">{body}</asset-clip>')
        end = base + total
        if fade:   # 끝을 부드럽게 검은 화면으로 (소리도 함께)
            ff = ck.frames(END_FADE_SEC)
            spine.append(f'      <transition name="Cross Dissolve" offset="{ck.f(end - ff // 2)}" duration="{ck.f(ff)}">'
                         f'<filter-video ref="rx" name="Cross Dissolve"/></transition>')
            spine.append(f'      <gap name="Gap" offset="{ck.f(end)}" start="3600s" duration="{ck.f(ff - ff // 2)}"/>')
            end += ff - ff // 2
        body_X.append(f'    <project name={quoteattr(pr["name"])}>\n'
                      f'      <sequence format="r1" duration="{ck.f(end)}" tcStart="0s" tcFormat="NDF" '
                      f'audioLayout="stereo" audioRate="{seq_rate}">\n      <spine>')
        body_X += spine
        body_X.append('      </spine>\n      </sequence>\n    </project>')
    # 보관함 위치를 정해 두면 파이널컷이 '보관함 만들기' 창 없이 거기에 바로 넣음(없으면 새로 만듦)
    X.append('</resources>\n<library' + (f' location={quoteattr(library_url(library))}' if library else '') + '>')
    X.append(f'  <event name={quoteattr(event_name)}>')
    X += body_X
    X.append('  </event>\n</library>\n</fcpxml>\n')
    out.write_text("\n".join(X), "utf-8")
    return out


def library_url(lib: Path) -> str:
    return "file://" + quote(Path(lib).as_posix()).rstrip("/") + "/"


def fix_file(path: Path, library: Path | None = None) -> bool:
    """예전에 만든 프로젝트 파일 고치기: 영상 형식에 파이널컷 표준 이름이 없으면 붙이고, 보관함 위치가 없으면 넣음."""
    import re
    s = path.read_text("utf-8")
    changed = False
    if library and "\n<library>" in s:
        s = s.replace("\n<library>", f"\n<library location={quoteattr(library_url(library))}>", 1)
        changed = True
    m = re.search(r'<format id="r1" frameDuration="(\d+)/(\d+)s" width="(\d+)" height="(\d+)"/>', s)
    if not m:
        if changed:
            path.write_text(s, "utf-8")
        return changed
    den, num, w, h = (int(x) for x in m.groups())
    fnum, fden, fname = std_format(num, den, w, h)
    nm = f' name="{fname}"' if fname else ""
    new = f'<format id="r1"{nm} frameDuration="{fden}/{fnum}s" width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>'
    path.write_text(s.replace(m.group(0), new, 1), "utf-8")
    return True
