"""컷편집: 긴 침묵 줄이기 + AI가 고른 뺄 부분 빼기 → '남길 구간' 목록."""
import wave
from pathlib import Path

import numpy as np

HOP = 0.025  # 25ms


def energy(wav: Path, cache: Path) -> np.ndarray:
    if cache.exists():
        return np.load(cache)
    out = []
    with wave.open(str(wav)) as w:
        sr = w.getframerate()
        hop = int(sr * HOP)
        while True:
            raw = w.readframes(hop * 40000)
            if not raw:
                break
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            n = len(x) // hop
            if n == 0:
                break
            out.append(np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-10))
    e = np.concatenate(out) if out else np.zeros(0, dtype=np.float32)
    np.save(cache, e)
    return e


def silences(e: np.ndarray, t0: float, t1: float, min_len: float = 1.2, keep: float = 0.35) -> list:
    """[t0,t1] 안에서 min_len초 넘는 침묵을 찾아, 앞뒤 keep초만 남기고 뺄 구간으로 돌려줍니다."""
    a, b = int(t0 / HOP), min(len(e), int(t1 / HOP))
    seg = e[a:b]
    if len(seg) == 0:
        return []
    # 이 구간 말소리 크기에 맞춘 침묵 기준
    thr = max(0.004, float(np.percentile(seg, 70)) * 0.08)
    quiet = seg < thr
    out, i, n = [], 0, len(seg)
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            s, en = t0 + i * HOP, t0 + j * HOP
            if en - s >= min_len:
                out.append((s + keep, en - keep))
            i = j
        else:
            i += 1
    return out


def _loud(e: np.ndarray, t0: float, t1: float, ref: np.ndarray) -> np.ndarray:
    """[t0,t1] 안의 25ms 칸마다 말소리가 있는지 (기준은 그 순서 전체의 소리 크기)."""
    thr = max(0.004, float(np.percentile(ref, 70)) * 0.08) if len(ref) else 0.004
    return e[int(t0 / HOP):min(len(e), int(t1 / HOP))] >= thr


def snap_part(e: np.ndarray, segs: list, st: float, en: float) -> tuple:
    """순서의 시작·끝을 실제 첫 말과 마지막 말에 맞춥니다.
    받아쓰기는 가끔 사람이 걸어 나오는 시간까지 한 줄로 묶어서, 그 줄 안의 긴 침묵(3초 넘음) 뒤를 시작으로 봅니다."""
    ref = e[int(st / HOP):min(len(e), int(en / HOP))]
    inside = [x for x in segs if x["end"] > st + 0.3 and x["start"] < en - 0.3]
    if not inside or len(ref) == 0:
        return st, en
    # 시작
    first = inside[0]
    w0, w1 = max(st, first["start"] - 1.0), min(en, max(first["end"], st + 2.0))
    loud = _loud(e, w0, w1, ref)
    onset = None
    i, n, last_gap_end = 0, len(loud), None
    while i < n:   # 3초 넘는 침묵이 있으면 그 뒤가 진짜 시작
        if not loud[i]:
            j = i
            while j < n and not loud[j]:
                j += 1
            if (j - i) * HOP >= 3.0 and j < n:
                last_gap_end = j
            i = j
        else:
            i += 1
    k0 = last_gap_end if last_gap_end is not None else (int(np.argmax(loud)) if loud.any() else None)
    if k0 is not None:
        onset = w0 + k0 * HOP
    new_st = max(0.0, onset - 0.5) if onset is not None else st
    # 끝: 마지막 줄 안에서 소리가 마지막으로 난 곳
    last = inside[-1]
    v0, v1 = max(new_st + 1.0, last["start"]), min(en + 1.0, last["end"] + 0.3)
    loud = _loud(e, v0, v1, ref)
    new_en = v0 + (len(loud) - int(np.argmax(loud[::-1]))) * HOP + 0.3 if loud.any() else en
    if new_en - new_st < 10:   # 이상하면 원래대로
        return st, en
    return round(new_st, 2), round(new_en, 2)


def keep_ranges(t0: float, t1: float, removes: list) -> list:
    """전체 [t0,t1]에서 removes를 뺀 남길 구간들 (원본 영상 기준 초)."""
    rs = sorted((max(t0, a), min(t1, b)) for a, b in removes if b > a)
    out, cur = [], t0
    for a, b in rs:
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if t1 > cur:
        out.append((cur, t1))
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a >= 0.3]


def remap_cues(cues: list, ranges: list) -> list:
    """원본 기준 자막 (시작, 끝, 글) → 컷편집 후 영상 기준 시각으로."""
    out, base = [], 0.0
    for a, b in ranges:
        for s, e, t in cues:
            s2, e2 = max(s, a), min(e, b)
            if e2 - s2 >= 0.25:
                s3, e3 = base + s2 - a, base + e2 - a
                # 한 문장 중간을 잘라도 자막은 한 번만 (바로 이어지는 같은 글은 합침)
                if out and out[-1][2] == t and s3 - out[-1][1] < 0.15:
                    out[-1] = (out[-1][0], e3, t)
                else:
                    out.append((s3, e3, t))
        base += b - a
    return out
