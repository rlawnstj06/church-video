"""글꼴: 프로그램에 들어 있는 프리텐다드(assets/fonts)를 먼저 쓰고, 없으면 맥 기본 한글 글꼴(Apple SD Gothic Neo)."""
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

CANDIDATES = [
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "/Library/Fonts/NanumGothicBold.ttf",
]


REGULAR_CANDIDATES: list = []   # 비어 있으면 CANDIDATES에서 보통 굵기를 찾음

BOLD_ORDER = ["heavy", "extrabold", "bold", "semibold"]
REGULAR_ORDER = ["medium", "regular", "semibold"]


@lru_cache(maxsize=None)
def _source(order: tuple, paths: tuple):
    for path in paths:
        if not Path(path).exists():
            continue
        best = None
        for idx in range(20):
            try:
                f = ImageFont.truetype(path, 20, index=idx)
            except OSError:
                break
            style = f.getname()[1].lower()
            rank = next((r for r, k in enumerate(order) if k in style), 9)
            if best is None or rank < best[0]:
                best = (rank, idx)
        if best:
            return path, best[1]
    raise RuntimeError("한글 글꼴을 찾지 못했어요. (맥의 Apple SD Gothic Neo 글꼴이 필요해요)")


APP_FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def app_font(weight: str) -> Path | None:
    f = APP_FONTS / f"Pretendard-{weight}.otf"
    return f if f.exists() else None


@lru_cache(maxsize=None)
def weight(name: str, size: int):
    """name: Regular / Medium / SemiBold / Bold / ExtraBold. 프리텐다드가 없으면 맥 글꼴의 비슷한 굵기."""
    f = app_font(name)
    if f:
        return ImageFont.truetype(str(f), size)
    return bold(size) if name in ("SemiBold", "Bold", "ExtraBold") else regular(size)


@lru_cache(maxsize=None)
def bold(size: int):
    if app_font("Bold"):
        return ImageFont.truetype(str(app_font("Bold")), size)
    path, idx = _source(tuple(BOLD_ORDER), tuple(CANDIDATES))
    return ImageFont.truetype(path, size, index=idx)


@lru_cache(maxsize=None)
def regular(size: int):
    """보조 글씨용 보통 굵기 (본문, 날짜 등). 굵기를 섞어야 깔끔해 보임."""
    if app_font("Regular"):
        return ImageFont.truetype(str(app_font("Regular")), size)
    path, idx = _source(tuple(REGULAR_ORDER), tuple(REGULAR_CANDIDATES or CANDIDATES))
    return ImageFont.truetype(path, size, index=idx)
