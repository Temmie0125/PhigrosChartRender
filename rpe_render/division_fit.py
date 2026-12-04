"""Experimental fitting of non-power-of-two official chart divisions."""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from math import isclose
from typing import NamedTuple

from .models import ChartData
from .timeline import map_line_beat

FIT_TOLERANCE_BEATS = 1.0 / 16.0  # 64th-note tolerance
GRID_ALIGNMENT_TOLERANCE_BEATS = 1.0 / 64.0
MIN_INTERVALS = 3
MIN_SPAN_BEATS = 0.5
MAX_DIVISION_DENOMINATOR = 128
MAX_SEQUENCE_INTERVALS = 128
MAX_GRID_STEP = 2

# 精确整数分音判定容差（按分音数值计）。官谱判定线的 bpm/bpm_factor 为精确
# 书写值，精确写出的分音区间在 display 拍空间与 4/d 的偏差仅来自浮点舍入。
EXACT_DIVISION_TOLERANCE = 1e-6

# 官谱 1/32 交错近似规则表（官谱库 1093 谱普查实证，仅三连音/五连音家族）：
# 非 2 幂分音按理想间隔 128/d（书写 T 单位）累积舍入到整数 T 网格，例如
#   12 分 → 每拍 (11, 10, 11)      （595 处纯匹配）
#   24 分 → 每拍 (5, 6, 5, 5, 6, 5)（793 处纯匹配）
#   10 分 → 每 2 拍 (13, 13, 12, 13, 13)（opia 365-367 拍等）
#    6 分 → 每 2 拍 (21, 22, 21)
# 匹配与相位无关（累积位置逐点比对），并覆盖 ±2T 内的手写粗糙变体
# （如 (12, 9, 11) / (11, 9, 12)）。五连音以上家族与 48+ 分在库内无交错
# 证据（此类时值官谱改用多 BPM 判定线精确书写，见 _is_exact_division_interval）。
OFFICIAL_RULE_DIVISIONS = (6, 10, 12, 20, 24)
# 规则匹配容差（书写 T 单位）：绝对上限 2T（= 1/16 拍，与 FIT_TOLERANCE 一致），
# 并按理想步长的 25% 封顶，防止小步长分音被过宽的绝对容差误匹配。
RULE_SLOP_T = 2.0
RULE_SLOP_STEP_RATIO = 0.25
# 书写 2 幂 T 间隔是精确节奏切分（如附点节奏 12T+8T+12T 中的 8T），
# 不是近似写法的成员，含此类成员的窗口不参与规则匹配。
NATIVE_WRITTEN_T = frozenset((1, 2, 4, 8, 16, 32, 64, 128, 256))


class _RhythmPoint(NamedTuple):
    """合并时间轴上的一个节奏点（按 display 去重后的 Note 开始时刻）。"""

    beat: float  # 主谱面 display 拍
    line_index: int  # 归属判定线（跨线同刻时取首条，见 fit_official_divisions）
    bpm_factor: float  # 该线 display = 本地拍 × factor
    written_t: float  # 本地书写 T（= 本地拍 × 32，官谱为精确整数）
    # 该拍存在 Tap/Hold（可被拟合移动）。Drag/Flick 只锚定不移动，若规则
    # 窗口包含此类纯非移动拍，移动后的 Tap 会与原位 Drag 交错错位。
    movable: bool = True


def _is_power_of_two(value: int) -> bool:
    return value > 0 and value & (value - 1) == 0


# 相邻窗口的区间值高度重复（同一节奏型反复出现），缓存精确分音判定；
# 常驻进程（API 服务）中使用有界缓存防止长期增长。
@lru_cache(maxsize=65_536)
def _is_exact_division_interval(interval: float) -> bool:
    """间隔是否已精确落在某个整数分音网格上（display 拍空间）。

    官谱允许每条判定线独立 BPM：谱面常在 f = base/bpm ≠ 1 的线上精确写出
    2 幂书写时值，使其 sounding 时值为任意整数分音（如 0.8 系数线上的书写
    16 分精确 sounding 为 20 分，间隔恰为 0.2 拍）。这类区间是真实节奏
    边界，不能被近似窗口吸附或移动。

    f = 1 时 4/interval 为整数当且仅当 interval 为 2 幂（128/s 为整数 ⇔
    s 整除 128），因此单线谱面与本函数的行为和旧的 2 幂判定完全一致。
    """
    if interval <= 0.0:
        return False
    division = 4.0 / interval
    nearest = round(division)
    return (
        3 <= nearest <= MAX_DIVISION_DENOMINATOR
        and isclose(division, nearest, rel_tol=0.0, abs_tol=EXACT_DIVISION_TOLERANCE)
    )


def _official_rule_division(written: list[float]) -> int | None:
    """官谱交错规则匹配：返回近似写的分音 d，未命中返回 None。

    匹配条件（相位无关）：窗口内全部书写间隔均非 2 幂（2 幂成员是精确
    切分而非近似成员），且逐点累积位置与理想网格 m×(128/d)T 的偏差都在
    容差内（容差 = min(RULE_SLOP_T, RULE_SLOP_STEP_RATIO × 理想步长)）。
    """
    count = len(written)
    if count < MIN_INTERVALS:
        return None
    if any(value in NATIVE_WRITTEN_T for value in written):
        return None
    total = sum(written)
    for division in OFFICIAL_RULE_DIVISIONS:
        span = 128.0 * count / division
        if abs(total - span) > RULE_SLOP_T:
            continue
        slop = min(RULE_SLOP_T, RULE_SLOP_STEP_RATIO * span / count)
        cumulative = 0.0
        for step in range(count + 1):
            if abs(cumulative - step * span / count) > slop:
                break
            if step < count:
                cumulative += written[step]
        else:
            return division
    return None


def _candidate_division(points: list[_RhythmPoint], start: int, end: int) -> float | None:
    """Return the coarsest non-power-of-two grid fitting a time window."""
    interval_count = end - start
    span = points[end].beat - points[start].beat
    if interval_count < MIN_INTERVALS or span < MIN_SPAN_BEATS:
        return None
    raw_intervals = [
        points[index + 1].beat - points[index].beat for index in range(start, end)
    ]
    # 官谱交错规则预检：整段窗口同线、全部节拍可移动（存在 Tap/Hold）且
    # 书写模式命中规则表时，直接按规则分音吸附，不再走通用容差搜索。
    # 手写粗糙变体（(12,9,11) 等）偏离理想网格最多 1.33T，超出通用逻辑的
    # 锚点容差（1/64 拍 = 0.5T），只有规则路径能识别；同时规则路径不会
    # 破坏其它精确/近似段落的现有行为。
    line_indices = {points[index].line_index for index in range(start, end + 1)}
    if len(line_indices) == 1 and all(
        points[index].movable for index in range(start, end + 1)
    ):
        written = [
            points[index + 1].written_t - points[index].written_t
            for index in range(start, end)
        ]
        division = _official_rule_division(written)
        if division is not None:
            return 4.0 / division * points[start].bpm_factor
    # An exact supported interval is a hard rhythm boundary.  Without this
    # guard, a neighbouring 24th-note run can absorb 16th/32nd notes because
    # their numeric difference still falls inside the intentionally generous
    # 1/16-beat approximation tolerance.
    # A frequent official pattern is ``24th jump, 12th, native 8th``.  The
    # final native interval is a rhythmic boundary (the half-beat anchor),
    # not part of the approximated grid.  Keep it as an endpoint while
    # fitting the two preceding intervals.  Native intervals in the middle
    # of a candidate remain hard boundaries unless they form a single native
    # half-beat bridge between non-native intervals (e.g. Doll at beat 82:
    # 12th, 8th, 24th).  That bridge is three fitted 24th grid steps and is
    # still an exact native boundary, so allowing it does not move the anchor.
    trailing_native = _is_exact_division_interval(raw_intervals[-1])
    fit_intervals = raw_intervals[:-1] if trailing_native else raw_intervals
    if len(fit_intervals) < (MIN_INTERVALS - 1 if trailing_native else MIN_INTERVALS):
        return None
    native_indices = [
        index for index, value in enumerate(fit_intervals)
        if _is_exact_division_interval(value)
    ]
    if native_indices:
        # Only an internal half-beat may bridge two approximated intervals;
        # other native intervals remain hard boundaries as in the old logic.
        if any(
            value != 0.5
            for value in (fit_intervals[index] for index in native_indices)
        ) or any(index == 0 or index == len(fit_intervals) - 1 for index in native_indices):
            return None
    fit_end = start + len(fit_intervals)
    fit_span = points[fit_end].beat - points[start].beat
    if fit_span < MIN_SPAN_BEATS:
        return None

    # 除数上下界剪枝：由第一步长检查（step >= 1 且 step <= 2，原生例外
    # 恰为 3）可推出必要条件，从区间极值直接限定候选除数范围——
    # - 下界: round(v / interval) >= 1 要求 v / interval > 0.5（round(0.5)=0），
    #   即 interval < 2·v_min，故 division = 4/interval > 2/v_min；
    # - 上界: round(v / interval) <= 3 等价于 v / interval < 3.5
    #   （round(3.5)=4），取 v_max 得 division < 14/v_max。
    # 两端各放宽 1 档吸收浮点误差，保证旧实现可能命中的除数绝不被跳过。
    # 区间极差过大（v_max > 约 7·v_min）时上下界为空，无需逐档尝试。
    min_interval = min(fit_intervals)
    if min_interval <= 0.0:
        return None
    max_interval = max(fit_intervals)
    division_low = max(3, int(2.0 / min_interval) - 1)
    division_high = min(MAX_DIVISION_DENOMINATOR, int(14.0 / max_interval) + 2)
    if division_low > division_high:
        return None

    # Preserve the sequence's actual boundary.  Special divisions such as
    # 10ths may start on an integer beat that is not itself a global multiple
    # of 4/10, so snapping the anchor to the fitted interval would be wrong.
    anchor = points[start].beat
    for division in range(division_low, division_high + 1):
        if _is_power_of_two(division):
            continue
        interval = 4.0 / division
        # 步长检查与容差检查融合为单遍短路扫描：逐区间计算 step，任一
        # 区间违反步长或容差立即换下一除数，避免先物化全部 grid_steps。
        for value in fit_intervals:
            step = round(value / interval)
            if step < 1 or step > MAX_GRID_STEP and not (
                _is_exact_division_interval(value)
                and step == MAX_GRID_STEP + 1
            ):
                break
            if abs(value - step * interval) > FIT_TOLERANCE_BEATS:
                break
        else:
            if any(
                abs(
                    anchor
                    + round((points[index].beat - anchor) / interval) * interval
                    - points[index].beat
                )
                > GRID_ALIGNMENT_TOLERANCE_BEATS
                for index in range(start, end + 1)
            ):
                continue
            return interval
    return None


def _fit_time_sequence(points: list[_RhythmPoint]) -> dict[float, float]:
    """Find maximal contiguous fitted runs among sorted unique beat times."""
    if len(points) < MIN_INTERVALS + 1:
        return {}

    mapping: dict[float, float] = {}
    start = 0
    while start + MIN_INTERVALS < len(points):
        best_end: int | None = None
        best_interval: float | None = None
        end_limit = min(len(points), start + MAX_SEQUENCE_INTERVALS + 1)
        for end in range(start + MIN_INTERVALS, end_limit):
            candidate = _candidate_division(points, start, end)
            if candidate is not None:
                best_end, best_interval = end, candidate
        if best_end is None or best_interval is None:
            start += 1
            continue
        anchor = points[start].beat
        for index in range(start, best_end + 1):
            grid_index = round((points[index].beat - anchor) / best_interval)
            mapping[points[index].beat] = anchor + grid_index * best_interval
        # Reuse the last note as the next run's anchor. Adjacent rhythm runs
        # commonly share a boundary beat, and skipping it can leave the first
        # few approximated notes of the following run unfitted.
        start = best_end
    return mapping


def fit_official_divisions(chart: ChartData) -> int:
    """Fit eligible Tap/Hold starts in-place and return changed Note count.

    Drag and Flick starts may anchor a fitted grid but are never moved. Notes
    sharing one original mapped beat are fitted together, preserving
    simultaneous groups. The chart is mutated only when the caller explicitly
    enables this feature.

    节奏点按 display 拍去重（跨线同刻保留首条线的书写归属），携带判定线
    的 bpm_factor 与本地书写 T，供窗口判定区分"精确书写"（多 BPM 线整数
    分音、2 幂书写值）与"1/32 交错近似"（官谱规则表）两类节奏段。
    """
    events: dict[float, list[tuple[object, object]]] = defaultdict(list)
    seen_beats: set[float] = set()
    points: list[_RhythmPoint] = []
    for line_index, line in enumerate(chart.judge_line_list):
        bpm_factor = float(line.bpm_factor)
        for note in line.notes:
            display_beat = map_line_beat(line, note.start_time_beat)
            movable = note.type in (1, 2)
            if movable:
                events[display_beat].append((line, note))
            if display_beat in seen_beats:
                continue
            seen_beats.add(display_beat)
            points.append(
                _RhythmPoint(
                    beat=display_beat,
                    line_index=line_index,
                    bpm_factor=bpm_factor,
                    written_t=note.start_time_beat * 32.0,
                    movable=movable,
                )
            )
    points.sort(key=lambda point: point.beat)

    mapping = _fit_time_sequence(points)
    changed = 0
    for original_beat, fitted_beat in mapping.items():
        if isclose(original_beat, fitted_beat, rel_tol=0.0, abs_tol=1e-12):
            continue
        for line, note in events.get(original_beat, ()):
            note.start_time_beat = fitted_beat / float(line.bpm_factor)
            changed += 1
    return changed


__all__ = ["fit_official_divisions"]
