"""Claude가 받아쓰기 전문을 읽고 예배 순서 구간, 뺄 부분, 쇼츠를 정합니다."""
import json
from pathlib import Path

from app import claude_cli

# 순서 이름 → (영상 제목에 쓸 이름, Claude에게 주는 설명)
PART_INFO = {
    "찬양": ("찬양", "찬양팀이 노래로 찬양하는 시간. 여러 곡이 이어지면 하나로 묶음. 예배 앞부분의 본 찬양 시간이며, 노래 사이 인도자의 짧은 멘트는 포함. 소리 유형표의 M이 길게 이어지는 곳이 단서."),
    "기도": ("대표기도", "대표기도. 성도 한 사람이 강대상에 나와서 하는 기도로, 보통 '하나님 아버지', '사랑의 주님' 등으로 시작해 '예수님의 이름으로 기도드립니다. 아멘'으로 끝남. "
                     "대표기도하는 사람의 첫 말부터 마지막 '아멘'까지만. 그 앞뒤의 목사님·사회자 기도와 말, 설교 후 기도, 축도는 넣지 않음."),
    "말씀암송": ("성경암송", "성경 구절을 외워서 낭송하는 순서. 장·절을 말하고 구절을 이어 말함. 설교 본문 봉독과는 내용으로 구분. "
                       "암송하는 사람의 첫 말부터 마지막 말('아멘' 등)까지만. 사회자의 소개나 부탁 말은 넣지 않음."),
    "설교": ("설교", "목사님의 설교. 본문 읽기 직후부터, 설교를 마치며 '기도하겠습니다'라고 말한 데까지 (그 말이 여러 번 나오면 실제 기도가 시작되기 바로 앞의 것). "
                   "그 뒤의 기도, 헌금, 축도는 넣지 않음."),
    "광고": ("광고", "교회 소식 광고 시간."),
    "특송": ("특송", "특별 찬양(한두 사람이나 성가대가 부르는 노래). 본 찬양 시간과는 다른 순서."),
    "축도": ("축도", "예배 마지막 목사님의 축복기도."),
}

# 말로 하는 순서: 시작·끝을 실제 말소리에 맞춤 (사람이 걸어 들어오고 나가는 장면이 안 나오게)
SNAP_TYPES = ("기도", "말씀암송", "설교")

GUIDE = """당신은 한국 교회의 예배 영상 편집자입니다. 아래(표준입력)로 예배 전체 녹화의 음성 받아쓰기(자동 음성인식이라 오타가 있음)와 10초 단위 소리 유형표가 주어집니다.
도구는 쓰지 말고, 주어진 내용만 보고 답하세요.

찾을 순서:
{types}

규칙:
- 시작은 그 순서의 첫 말/첫 소리 바로 앞, 끝은 마지막 말('아멘' 등) 바로 뒤. 사회자의 '다음은 ○○○ 집사님의 대표기도가 있겠습니다' 같은 소개와, 사람이 걸어 나오거나 들어가는 시간은 넣지 않습니다.
- 영상에 없는 순서는 빼세요. 같은 종류는 하나만.
- person은 사회자 소개 등에서 이름이 확인될 때만 적고, 추측하지 마세요.
{cut_rule}{shorts_rule}- fixes: 자막에 쓸 받아쓰기에서 확실히 잘못 인식된 말(성경 인물·지명·책 이름, 교회 용어, 사람 이름 등)을 고칠 목록, 최대 40개.
  wrong은 받아쓰기에 실제로 나온 글자 그대로 2글자 이상, 확실하지 않으면 넣지 마세요.
- quotes: 설교 중 목사님이 성경 구절을 소리 내어 읽는 부분 (최대 8개, 각 4~25초). 화면에 구절 박스로 띄웁니다.
  ref는 '누가복음 4:18' 형식, text는 받아쓰기를 바탕으로 그 구절을 바르게 다듬은 글(80자 이내, 성경 말투 그대로).
  시작·끝은 읽기 시작한 줄과 다 읽은 줄의 시각. 확실하지 않으면 넣지 마세요. 설교가 없으면 빈 배열.
- 제목·문구는 과장 없이 교회다운 말투로.

설명 없이 아래 형식의 JSON 하나만 출력하세요. 시각은 모두 초(소수 가능) 단위 숫자입니다.
{{
  "parts": [
    {{"type": "{example_type}", "start": 0, "end": 0, "person": "",
      "headline": "썸네일 큰 글씨, 한 줄 12자 이내, 최대 2줄, 줄바꿈은 \\n",
      "summary": "유튜브 설명용 2~4문장",
      "remove": [{{"start": 0, "end": 0, "reason": "뺄 이유"}}]}}
  ],
  "sermon_title": "",
  "scripture": "설교 본문 (예: 요한복음 3:16-21), 모르면 빈 문자열",
  "shorts": [{{"start": 0, "end": 0, "title": "쇼츠 제목 40자 이내", "hook": "화면 위 큰 글씨, 한 줄 10자 이내, 최대 2줄"}}],
  "quotes": [{{"start": 0, "end": 0, "ref": "누가복음 4:18", "text": "구절"}}],
  "sermon_summary": "설교 요약 4~7문장 (주보·단체방 공유용). 설교를 못 찾았으면 빈 문자열",
  "fixes": [{{"wrong": "받아쓰기에서 잘못 인식된 말", "right": "바른 말"}}],
  "notes": "경계가 애매했던 점 등 사람이 확인할 것. 없으면 빈 문자열"
}}"""

CUT_RULE = ("- remove: 각 순서 안에서 빼면 좋은 부분(마이크·음향 문제, 말을 잘못해서 다시 한 부분, 긴 준비·대기 시간 등)."
            " 내용이 있는 말은 절대 빼지 마세요. 없으면 빈 배열.\n")
SHORTS_RULE = ("- 쇼츠: 설교에서 따로 떼어도 뜻이 통하고 마음에 와닿는 부분 {n}개({a}~{b}초)."
               " 문장 중간에서 시작하거나 끝나지 않게 받아쓰기 줄의 시작·끝 시각을 그대로 쓰세요.\n")


def _fmt(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def build_stdin(segs: list, timeline: str, info: dict, s: dict) -> str:
    lines = [f"[{x['start']:.1f}-{x['end']:.1f}s | {_fmt(x['start'])}] {x['text']}" for x in segs]
    tl = [f"{_fmt(i * 10)} {timeline[i:i + 6]}" for i in range(0, len(timeline), 6)]
    known = [f"{k}: {v}" for k, v in [("교회", s["church_name"]), ("예배", s["service_name"]),
                                     ("설교자", s["pastor_name"]), ("찬양팀", s["praise_team"])] if v.strip()]
    if info.get("scripture"):
        known.append(f"설교 본문(주보): {info['scripture']} ← scripture에 그대로 쓰세요")
    for k, label in [("prayer_person", "이번 주 대표기도"), ("recite_person", "이번 주 말씀암송")]:
        if info.get(k):
            known.append(f"{label}: {info[k]}")
    if info.get("sermon_title"):
        known.append(f"설교 제목(주보): {info['sermon_title']} ← sermon_title에 그대로 쓰세요")
    return ("## 알고 있는 정보\n" + "\n".join(known) +
            "\n\n## 소리 유형표 (10초 단위, M=음악·노래, S=말, .=조용)\n" + "\n".join(tl) +
            "\n\n## 받아쓰기\n" + "\n".join(lines))


def analyze(segs, timeline, info, s: dict, opts: dict, duration: float, work: Path) -> dict:
    out_json = work / "plan.json"
    if out_json.exists():
        return json.loads(out_json.read_text("utf-8"))
    types = [t for t in opts["parts"] if t in PART_INFO]
    if opts.get("shorts") and "설교" not in types:
        types.append("설교")
    if opts.get("full_service"):  # 전체 예배 영상의 챕터를 위해 모든 순서를 찾음
        types += [t for t in PART_INFO if t not in types]
    prompt = GUIDE.format(
        types="\n".join(f"- {t}: {PART_INFO[t][1]}" for t in types),
        cut_rule=CUT_RULE if opts.get("cut_ai") else "- remove는 항상 빈 배열로 두세요.\n",
        shorts_rule=SHORTS_RULE.format(n=opts["shorts_count"], a=30, b=58) if opts.get("shorts")
        else "- shorts는 빈 배열로 두세요.\n",
        example_type="|".join(types),
    )
    plan = claude_cli.ask_json(prompt, build_stdin(segs, timeline, info, s), s.get("claude_model", ""), work)
    plan = _fix(plan, segs, types, opts, duration)
    out_json.write_text(json.dumps(plan, ensure_ascii=False, indent=2), "utf-8")
    return plan


def _s(v) -> str:
    """Claude 답의 글자 값. 없거나 null이면 빈 글자."""
    return "" if v is None else str(v).strip()


def _fix(plan: dict, segs: list, types: list, opts: dict, duration: float) -> dict:
    """시각을 영상 안으로 맞추고 앞뒤 여유를 둡니다. 형식이 이상한 항목은 버립니다."""
    if not isinstance(plan, dict):
        plan = {}
    parts = []
    for p in plan.get("parts") or []:
        if not isinstance(p, dict):
            continue
        try:
            # 말로 된 순서는 여유를 두지 않음 — 나중에 소리 크기를 보고 첫 말·마지막 말에 딱 맞춤 (cuts.snap_part)
            pad = (0.0, 0.0) if p.get("type") in SNAP_TYPES else (1.0, 2.0)
            st, en = max(0.0, float(p["start"]) - pad[0]), min(duration, float(p["end"]) + pad[1])
        except (KeyError, TypeError, ValueError):
            continue
        if p.get("type") not in types or en - st < 15:
            continue
        rm = []
        for r in p.get("remove") or []:
            if not isinstance(r, dict):
                continue
            try:
                a, b = max(st, float(r["start"])), min(en, float(r["end"]))
            except (KeyError, TypeError, ValueError):
                continue
            if b - a >= 3:   # 짧은 것까지 자르면 화면이 툭툭 튀어 보여서 3초 넘는 것만
                rm.append({"start": round(a, 2), "end": round(b, 2), "reason": _s(r.get("reason"))})
        parts.append({"type": p["type"], "start": round(st, 2), "end": round(en, 2),
                      "person": _s(p.get("person")), "headline": _s(p.get("headline")),
                      "summary": _s(p.get("summary")), "remove": rm if opts.get("cut_ai") else []})
    parts.sort(key=lambda x: x["start"])
    chapters = [{"type": p["type"], "start": p["start"]} for p in parts]
    sermon = next((p for p in parts if p["type"] == "설교"), None)
    # 쇼츠·챕터 때문에 찾았더라도, 사용자가 고르지 않은 순서는 영상으로 만들지 않음
    parts = [p for p in parts if p["type"] in opts["parts"]]

    fixes = []
    for f in plan.get("fixes") or []:
        try:
            a, b = str(f["wrong"]).strip(), str(f["right"]).strip()
        except (KeyError, TypeError):
            continue
        if len(a) >= 2 and b and a != b:
            fixes.append({"wrong": a, "right": b})

    shorts, mx = [], 58.0
    for sh in (plan.get("shorts") or []) if opts.get("shorts") else []:
        if not isinstance(sh, dict):
            continue
        try:
            a, b = float(sh["start"]), float(sh["end"])
        except (KeyError, TypeError, ValueError):
            continue
        starts = [x["start"] for x in segs if x["start"] <= a + 0.5]
        a = max(starts) if starts else a
        ends = [x["end"] for x in segs if b - 0.5 <= x["end"] <= a + mx]
        b = min(ends) if ends else b
        if b - a > mx:
            inside = [x["end"] for x in segs if a < x["end"] <= a + mx]
            b = max(inside) if inside else a + mx
        if b - a >= 10:
            shorts.append({"start": round(max(0, a - 0.2), 2), "end": round(min(duration, b + 0.4), 2),
                           "title": _s(sh.get("title")), "hook": _s(sh.get("hook"))})
    quotes = []
    for q in plan.get("quotes") or []:
        if not sermon or not isinstance(q, dict):
            continue
        try:
            a, b = float(q["start"]), float(q["end"])
        except (KeyError, TypeError, ValueError):
            continue
        a, b = max(a, sermon["start"]), min(b, sermon["end"])
        text = _s(q.get("text"))[:90]
        if 3 <= b - a <= 40 and text:
            quotes.append({"start": round(a, 2), "end": round(b + 0.5, 2), "ref": _s(q.get("ref")), "text": text})
    return {"parts": parts, "sermon_title": _s(plan.get("sermon_title")), "quotes": quotes[:10],
            "scripture": _s(plan.get("scripture")), "shorts": shorts[: opts.get("shorts_count", 2)],
            "sermon_summary": _s(plan.get("sermon_summary")) if sermon else "",
            "chapters": chapters, "fixes": fixes[:40], "notes": _s(plan.get("notes"))}
