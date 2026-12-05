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


def build(projects: list, video: Path, vinfo: dict, logo_png: Path | None, event_name: str, out: Path,
          voice_isolation: bool = False):
    """projects: [{"name": str, "ranges": [(시작, 끝)...] (원본 기준 초), "cues": [(시작, 끝, 글)] (원본 기준)}]"""
    w, h = vinfo["width"], vinfo["height"]
    fnum, fden, fname = std_format(vinfo["fps_num"], vinfo["fps_den"], w, h)
    ck = Clock(fnum, fden)
    ar = vinfo.get("audio_rate", 48000)
    seq_rate = {44100: "44.1k", 48000: "48k", 96000: "96k"}.get(ar, "48k")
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
    if logo_png:
        X.append(f'  <format id="r3" name="FFVideoFormatRateUndefined" width="{w}" height="{h}"/>')
        X.append(f'  <asset id="r4" name="로고" start="0s" duration="0s" hasVideo="1" videoSources="1" format="r3">\n'
                 f'    <media-rep kind="original-media" src={quoteattr(_url(logo_png))}/>\n  </asset>')
    card_ids = {}
    for n, pr in enumerate(projects):
        if pr.get("card"):
            if "r3" not in "".join(X):
                X.append(f'  <format id="r3" name="FFVideoFormatRateUndefined" width="{w}" height="{h}"/>')
            rid = f"rc{n}"
            card_ids[n] = rid
            X.append(f'  <asset id="{rid}" name="이름자막" start="0s" duration="0s" hasVideo="1" videoSources="1" format="r3">\n'
                     f'    <media-rep kind="original-media" src={quoteattr(_url(Path(pr["card"])))}/>\n  </asset>')
    X.append('</resources>\n<library>')
    X.append(f'  <event name={quoteattr(event_name)}>')

    ts = 0  # text-style 아이디 번호 (문서 전체에서 겹치면 안 됨)
    for n, pr in enumerate(projects):
        clips, pos = [], 0
        cues = sorted(pr.get("cues") or [])
        for a, b in pr["ranges"]:
            fa, fb = ck.frames(a), ck.frames(b)
            if fb - fa < 2:
                continue
            inner = []
            tf = _transform(pr.get("box"), w, h)   # 변형은 맨 앞 (연결된 로고·자막은 그대로)
            if tf:
                inner.append(tf)
            if logo_png:
                inner.append(f'        <video ref="r4" lane="1" offset="{ck.f(fa)}" name="로고" duration="{ck.f(fb - fa)}"/>')
            if n in card_ids and pos == 0:  # 이름 자막: 첫 조각의 1초~8초
                cs_, ce_ = fa + ck.frames(1.0), min(fb, fa + ck.frames(8.0))
                if ce_ - cs_ > ck.frames(1.0):
                    inner.append(f'        <video ref="{card_ids[n]}" lane="3" offset="{ck.f(cs_)}" name="이름자막" '
                                 f'duration="{ck.f(ce_ - cs_)}"/>')
            last_end = fa
            for s, e, text in cues:
                fs, fe = max(ck.frames(s), fa, last_end), min(ck.frames(e), fb)
                if fe - fs < 3:
                    continue
                ts += 1
                inner.append(
                    f'        <caption lane="2" offset="{ck.f(fs)}" name={quoteattr(text[:30])} duration="{ck.f(fe - fs)}" '
                    f'role="iTT?captionFormat=ITT.ko">\n'
                    f'          <text placement="bottom"><text-style ref="ts{ts}">{escape(text)}</text-style></text>\n'
                    f'          <text-style-def id="ts{ts}"><text-style font=".AppleSystemUIFont" fontSize="13" '
                    f'fontFace="Regular" fontColor="1 1 1 1" backgroundColor="0 0 0 1"/></text-style-def>\n'
                    f'        </caption>')
                last_end = fe
            fix = _audio_fix(pr.get("clean"), vinfo.get("audio_channels", 2), voice_isolation)
            if fix and vinfo.get("has_audio", True):   # 순서 규칙: 위 레이어·자막 다음, 필터 앞
                inner.append(fix)
            body = ("\n" + "\n".join(inner) + "\n      ") if inner else ""
            clips.append(f'      <asset-clip ref="r2" offset="{ck.f(pos)}" name={quoteattr(pr["name"])} '
                         f'start="{ck.f(fa)}" duration="{ck.f(fb - fa)}" format="r1" tcFormat="NDF">{body}</asset-clip>')
            pos += fb - fa
        X.append(f'    <project name={quoteattr(pr["name"])}>\n'
                 f'      <sequence format="r1" duration="{ck.f(pos)}" tcStart="0s" tcFormat="NDF" '
                 f'audioLayout="stereo" audioRate="{seq_rate}">\n      <spine>')
        X += clips
        X.append('      </spine>\n      </sequence>\n    </project>')
    X.append('  </event>\n</library>\n</fcpxml>\n')
    out.write_text("\n".join(X), "utf-8")
    return out


def fix_file(path: Path) -> bool:
    """예전에 만든 프로젝트 파일 고치기: 영상 형식에 파이널컷 표준 이름이 없으면 붙임."""
    import re
    s = path.read_text("utf-8")
    m = re.search(r'<format id="r1" frameDuration="(\d+)/(\d+)s" width="(\d+)" height="(\d+)"/>', s)
    if not m:
        return False
    den, num, w, h = (int(x) for x in m.groups())
    fnum, fden, fname = std_format(num, den, w, h)
    nm = f' name="{fname}"' if fname else ""
    new = f'<format id="r1"{nm} frameDuration="{fden}/{fnum}s" width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>'
    path.write_text(s.replace(m.group(0), new, 1), "utf-8")
    return True
