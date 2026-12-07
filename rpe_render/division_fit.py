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

# 乐理刻度集合（round(4/interval) 的合法输出，配合时值标记的附点/双附点
# 精确判定）：通用路径产出非乐理刻度标签的候选须通过保守双检。
_STANDARD_ROUND_DIVISIONS = frozenset((3, 4, 5, 6, 7, 8, 10, 12, 16, 20, 24, 32, 48, 64, 128))

# ==================== 复合节奏模板（M1） ====================
# 混合分音的官谱写法（如"24 分三连音后接 12 分"）不能用单一分音网格表示，
# 通用贪心会将其切成局部伪网格（6T 被吸成 20 分、7T 序列吸附到 division-18
# 等）。此处按谱库普查实证的复合型逐间隔匹配，命中区间在通用贪心之前整段
# 吸附到理想网格。理想时值以书写 T 单位表示（1 拍 = 32T）：
#   24 分 = 32/6 T，12 分 = 32/3 T，10 分 = 12.8 T，20 分 = 6.4 T，48 分 = 8/3 T。
# 模板按间隔数降序排列，扫描时最长优先；命中后从末点继续链式扫描。
TEMPLATE_CUM_SLOP_BASE_T = 2.0
TEMPLATE_CUM_SLOP_STEP_T = 0.15
_THIRD = 32.0 / 3.0
_SIXTH = 32.0 / 6.0
_TENTH = 12.8
_TWENTIETH = 6.4


class _CompositeTemplate(NamedTuple):
    """一条复合节奏型：分音标签序列 + 理想书写 T 间隔序列。"""

    labels: tuple[str, ...]
    intervals: tuple[float, ...]


_COMPOSITE_TEMPLATES = (
    _CompositeTemplate(
        ("24", "24", "10", "10", "10", "10", "10", "20", "20", "20", "20"),
        (_SIXTH, _SIXTH, _TENTH, _TENTH, _TENTH, _TENTH, _TENTH,
         _TWENTIETH, _TWENTIETH, _TWENTIETH, _TWENTIETH),
    ),
    _CompositeTemplate(
        ("16", "48", "12", "12"),
        (8.0, 8.0 / 3.0, _THIRD, _THIRD),
    ),
    _CompositeTemplate(
        ("24", "24", "12", "12"),
        (_SIXTH, _SIXTH, _THIRD, _THIRD),
    ),
    _CompositeTemplate(
        ("24", "24", "12"),
        (_SIXTH, _SIXTH, _THIRD),
    ),
    _CompositeTemplate(
        ("24", "32", "32"),
        (_SIXTH, 4.0, 4.0),
    ),
    _CompositeTemplate(
        ("24", "12"),
        (_SIXTH, _THIRD),
    ),
    _CompositeTemplate(
        ("12", "24"),
        (_THIRD, _SIXTH),
    ),
)

# ==================== 双端锚定乐理兜底（M4） ====================
# 两端书写点均落在整拍/半拍上的短链：跨度约束（Σ 时值 == 端点跨度，硬约束）
# 天然排除"时值正确但偏移节拍"的读法。仅处理通用贪心与模板均未命中的残余链，
# 时值取自乐理集合（标准分音 / 附点 / 双附点 / 连音步长整倍数）。
DUAL_PIN_MAX_SPAN_BEATS = 4.0
DUAL_PIN_MAX_INTERVALS = 8
DUAL_PIN_SUM_TOLERANCE_T = 1e-6
# 非标准连音倍数（m≥2 的 m×(4/d)）的先验罚项（书写 T）：总偏差相近时优先
# 标准时值读法（如 (37,15,4,8) 链中 15T 读作 8 分（16T，标准）而非
# 5×48 分（13.33T，非标准倍数），尽管后者逐点偏差略小）。
DUAL_PIN_TUPLET_PENALTY_T = 0.5
# 乐理分音集合的基准分母（不含 9/11/13 等非乐理除数，防止伪网格值混入）
_DUAL_PIN_DIVISIONS = (3, 4, 5, 6, 7, 8, 10, 12, 16, 20, 24, 32, 48, 64, 96, 128)
_DUAL_PIN_TUPLET_BASES = (6, 10, 12, 20, 24, 48)


class _RhythmPoint(NamedTuple):
    """合并时间轴上的一个节奏点（按 display 去重后的 Note 开始时刻）。"""

    beat: float  # 主谱面 display 拍
    line_index: int  # 归属判定线（跨线同刻时取首条，见 fit_official_divisions）
    bpm_factor: float  # 该线 display = 本地拍 × factor
    written_t: float  # 本地书写 T（= 本地拍 × 32，官谱为精确整数）
    # 该拍存在 Tap/Hold（可被拟合移动）。Drag/Flick 只锚定不移动；窗口内的
    # 不可移动节拍不参与吸附也不设限（位置保持书写值）。
    movable: bool = True


class _Fit(NamedTuple):
    """一个统一网格拟合结果：步长 + 拍点锚定相位（display 拍）。"""

    interval: float
    phi: float
    from_rule: bool  # 是否来自官谱交错规则预检（可跨越模板占用，见贪心阶段）


def _is_power_of_two(value: int) -> bool:
    return value > 0 and value & (value - 1) == 0


def _is_beat_aligned(beat: float) -> bool:
    """display 拍是否落在整拍或 1/2 拍上。

    这类节拍是谱面的节拍骨架：拟合吸附不得移动它们（不变量），并反过来
    作为理想网格相位的锚（"表面等距"写法首音前移 1T、锚点写歪 0.33T 等
    场景均由拍点锚定还原真实节奏）。
    """
    return abs(beat - round(beat * 2.0) / 2.0) <= 1e-9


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


def _resolve_grid_phi(
    points: list[_RhythmPoint], start: int, end: int, interval: float
) -> float | None:
    """拍点锚定相位：窗口内整拍/半拍书点必须互相一致地落在网格上。

    返回网格相位（display 拍，= 某个拍点锚的书点），所有拍点锚吸附后保持
    原位；无拍点锚时回落到窗口首点书写位置（与既有锚点相对行为一致）。
    拍点锚之间相距非整数步长时该网格不成立（返回 None）。
    """
    phi = None
    for index in range(start, end + 1):
        beat = points[index].beat
        if not _is_beat_aligned(beat):
            continue
        if phi is None:
            phi = beat
        else:
            offset = (beat - phi) / interval
            if abs(offset - round(offset)) > 1e-9:
                return None
    return phi if phi is not None else points[start].beat


def _snap_targets_ok(
    points: list[_RhythmPoint], start: int, end: int, interval: float, phi: float
) -> bool:
    """窗口内全部可移动节拍距网格 ≤ 0.5T；不可移动节拍不参与吸附不设限。"""
    for index in range(start, end + 1):
        if not points[index].movable:
            continue
        snapped = phi + round((points[index].beat - phi) / interval) * interval
        if abs(snapped - points[index].beat) > GRID_ALIGNMENT_TOLERANCE_BEATS:
            return False
    return True


def _candidate_division(
    points: list[_RhythmPoint], start: int, end: int
) -> _Fit | None:
    """Return the coarsest non-power-of-two grid fitting a time window."""
    interval_count = end - start
    span = points[end].beat - points[start].beat
    if interval_count < MIN_INTERVALS or span < MIN_SPAN_BEATS:
        return None
    raw_intervals = [
        points[index + 1].beat - points[index].beat for index in range(start, end)
    ]
    # 官谱交错规则预检：整段窗口同 bpm_factor（书写 T 比较只在同 factor 下
    # 有效；多线官谱同一乐句常分属不同判定线）且书写模式命中规则表时，按
    # 规则分音吸附。窗口含不可移动节拍不再整体拒绝——它们不参与吸附即可。
    factors = {points[index].bpm_factor for index in range(start, end + 1)}
    if len(factors) == 1:
        written = [
            points[index + 1].written_t - points[index].written_t
            for index in range(start, end)
        ]
        division = _official_rule_division(written)
        if division is not None:
            interval = 4.0 / division * points[start].bpm_factor
            # 规则路径不做 0.5T 吸附上限检查：规则本就以 ±2T 容差吸收手写
            # 粗糙变体并吸附到网格（如 (12,9,11)→1/3 拍）。仅要求拍点锚
            # 相位一致（无拍点锚时回落窗口首点）。
            phi = _resolve_grid_phi(points, start, end, interval)
            if phi is not None:
                return _Fit(interval, phi, True)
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
    for division in range(division_low, division_high + 1):
        if _is_power_of_two(division):
            continue
        interval = 4.0 / division
        # 步长检查与容差检查融合为单遍短路扫描：逐区间计算 step，任一
        # 区间违反步长或容差立即换下一除数，避免先物化全部 grid_steps。
        steps: list[int] = []
        for value in fit_intervals:
            step = round(value / interval)
            if step < 1 or step > MAX_GRID_STEP and not (
                _is_exact_division_interval(value)
                and step == MAX_GRID_STEP + 1
            ):
                break
            if abs(value - step * interval) > FIT_TOLERANCE_BEATS:
                break
            steps.append(step)
        else:
            # 全部步长为偶数的奇数除数 = 伪装的半整数分音网格（如 12T 均匀
            # 链吸附到 division-21 全 2 步，等效 10.5 分音）——非真实节奏，
            # 拒绝（拍点锚会使窗口中部相位重对中，让这类伪网格重新可达）。
            if division % 2 == 1 and all(step % 2 == 0 for step in steps):
                continue
            phi = _resolve_grid_phi(points, start, end, interval)
            if phi is None:
                continue
            if not _snap_targets_ok(points, start, end, interval, phi):
                continue
            # 拍点锚会把窗口中部相位重对中、使旧代码因远端累积偏差拒绝的
            # 伪网格（division-11/21 混合步长等）重新可达。只对"产出非乐理
            # 刻度标签"的候选做保守双检（拍点锚吸附与旧式 anchor 相对对齐
            # 须同时成立）；产出标准刻度的候选（如 12/24 分吸附）不受影响。
            produced_labels = {round(division / step) for step in set(steps)}
            if produced_labels - _STANDARD_ROUND_DIVISIONS:
                anchor = points[start].beat
                if any(
                    abs(
                        anchor
                        + round((points[index].beat - anchor) / interval) * interval
                        - points[index].beat
                    )
                    > GRID_ALIGNMENT_TOLERANCE_BEATS
                    for index in range(start, end + 1)
                    if points[index].movable
                ):
                    continue
            return _Fit(interval, phi, False)
    return None


# ==================== M1：复合模板前置扫描 ====================


def _match_composite_template(
    points: list[_RhythmPoint],
    start: int,
    template: _CompositeTemplate,
    established: dict[float, float] | None = None,
) -> dict[float, float] | None:
    """在 start 处匹配复合模板；命中返回 {书写拍: 目标拍}（仅可移动节拍）。

    ``established`` 是本轮扫描已确立的吸附映射：窗口与上一模板共享边界点
    时，沿用其已确立的目标位置作为相位锚（该点的真实网格位置已由更长的
    上下文决定，不能用本窗口的书写位置重新锚定）。

    匹配条件：
    - 窗口内所有节奏点同 bpm_factor（书写 T 比较的前提）；
    - 书写 2 幂成员必须与理想值精确一致（精确切分充当相位锚，不移动）；
    - 逐间隔偏差 ≤ min(2T, 25%×理想步长)，逐点累积偏差 ≤ 2T + 0.15T×k
      （累积界随窗口长度线性放宽，覆盖"表面等距"累计舍入漂移）；
    - 拍点锚（整拍/半拍书点）与已确立点之间相位一致，吸附后保持原位；
    - 不可移动节拍（Drag/Flick 独占拍）不参与吸附、不设限。
    """
    count = len(template.intervals)
    end = start + count
    if end >= len(points):
        return None
    factors = {points[index].bpm_factor for index in range(start, end + 1)}
    if len(factors) != 1:
        return None
    factor = points[start].bpm_factor
    written = [
        points[start + k + 1].written_t - points[start + k].written_t
        for k in range(count)
    ]
    for k, value in enumerate(written):
        if value in NATIVE_WRITTEN_T and abs(value - template.intervals[k]) > 1e-6:
            return None
        # 理想值为 2 幂精确切分的成员（如 24,32,32 的两个 4T）必须写得足够
        # 准（≤0.5T）：防止均匀 24 分段的粗糙间隔（6,5,4）被"数值更近"的
        # 复合模板误吸附（Rrharil 389 拍实证）。
        if template.intervals[k] in NATIVE_WRITTEN_T and (
            abs(value - template.intervals[k]) > 0.5
        ):
            return None
    cum_written = 0.0
    cum_ideal = 0.0
    for k in range(count):
        slop = min(RULE_SLOP_T, RULE_SLOP_STEP_RATIO * template.intervals[k])
        if abs(written[k] - template.intervals[k]) > slop:
            return None
        cum_written += written[k]
        cum_ideal += template.intervals[k]
        if abs(cum_written - cum_ideal) > (
            TEMPLATE_CUM_SLOP_BASE_T + TEMPLATE_CUM_SLOP_STEP_T * (k + 1)
        ):
            return None
    cum_display = [0.0]
    for value in template.intervals:
        cum_display.append(cum_display[-1] + value * factor / 32.0)
    phi = None
    for k in range(count + 1):
        beat = points[start + k].beat
        known = None if established is None else established.get(beat)
        if known is not None:
            # 已确立点：相位由既定目标反推（强约束，优先于书写位置）
            candidate = known - cum_display[k]
        elif _is_beat_aligned(beat):
            candidate = beat - cum_display[k]
        else:
            continue
        if phi is None:
            phi = candidate
        elif abs(candidate - phi) > 1e-9:
            return None
    if phi is None:
        phi = points[start].beat
    snaps: dict[float, float] = {}
    for k in range(count + 1):
        point = points[start + k]
        if not point.movable:
            continue
        snaps[point.beat] = phi + cum_display[k]
    return snaps


def _scan_composite_templates(
    points: list[_RhythmPoint],
) -> tuple[dict[float, float], frozenset[int]]:
    """前置阶段：链式最长匹配复合模板。

    Returns:
        (吸附映射, 已占用点索引集合)。已占用区间从后续通用贪心/兜底中扣除
        （窗口不得跨越占用点内部，但可以从占用末点继续起步）。
    """
    snaps: dict[float, float] = {}
    claimed: set[int] = set()
    index = 0
    total = len(points)
    while index < total:
        matched: tuple[_CompositeTemplate, dict[float, float]] | None = None
        for template in _COMPOSITE_TEMPLATES:
            result = _match_composite_template(points, index, template, snaps)
            if result is not None:
                matched = (template, result)
                break
        if matched is None:
            index += 1
            continue
        template, result = matched
        snaps.update(result)
        claimed.update(range(index, index + len(template.intervals) + 1))
        index += len(template.intervals)  # 末点共享，链式继续
    return snaps, frozenset(claimed)


# ==================== M4：双端锚定乐理兜底 ====================


@lru_cache(maxsize=1)
def _dual_pin_values() -> tuple[float, ...]:
    """乐理时值集合（书写 T 单位）：标准分音 / 附点 / 双附点 / 连音整倍数。"""
    values = {round(128.0 / division, 9) for division in _DUAL_PIN_DIVISIONS}
    for base in _DUAL_PIN_TUPLET_BASES:
        step = 128.0 / base
        multiple = 1
        while multiple * step <= 128.0:
            values.add(round(multiple * step, 9))
            multiple += 1
    for exponent in (3, 4, 5, 6):
        values.add(round(192.0 / 2**exponent, 9))  # 附点 N. = 6/2^k 拍
        values.add(round(224.0 / 2**exponent, 9))  # 双附点 N.. = 7/2^k 拍
    return tuple(sorted(values))


def _dual_pin_value_penalty(value: float) -> float:
    """非标准连音倍数（非 4/d 整除分母、非附点/双附点）的先验罚项。"""
    for division in _DUAL_PIN_DIVISIONS:
        if isclose(value, 128.0 / division, rel_tol=0.0, abs_tol=1e-6):
            return 0.0
    for exponent in (3, 4, 5, 6):
        if isclose(value, 192.0 / 2**exponent, rel_tol=0.0, abs_tol=1e-6):
            return 0.0
        if isclose(value, 224.0 / 2**exponent, rel_tol=0.0, abs_tol=1e-6):
            return 0.0
    return DUAL_PIN_TUPLET_PENALTY_T


def _dual_pin_match(
    points: list[_RhythmPoint],
    start: int,
    end: int,
    established: dict[float, float] | None = None,
) -> dict[float, float] | None:
    """双端锚定链的时值兜底：Σ(乐理时值) == 端点跨度（硬约束）。

    内部整拍/半拍节拍的累积时值必须精确等于其书写跨度（拍点不变量）；
    已确立点（前序阶段吸附过）的累积时值必须精确等于既定目标跨度；
    命中且至少一个可移动节拍需要移动时返回吸附映射，否则 None。
    """
    count = end - start
    factors = {points[index].bpm_factor for index in range(start, end + 1)}
    if len(factors) != 1:
        return None
    scale = points[start].bpm_factor / 32.0  # 书写 T → display 拍
    span_t = (points[end].beat - points[start].beat) / scale
    written = [
        points[start + k + 1].written_t - points[start + k].written_t
        for k in range(count)
    ]
    options: list[list[float]] = []
    for value in written:
        candidates = [
            candidate
            for candidate in _dual_pin_values()
            if abs(value - candidate)
            <= min(RULE_SLOP_T, RULE_SLOP_STEP_RATIO * candidate)
        ]
        if not candidates:
            return None
        options.append(candidates)
    pin_limits: dict[int, float] = {}
    for k in range(1, count):
        beat = points[start + k].beat
        known = None if established is None else established.get(beat)
        if known is not None:
            pin_limits[k] = (known - points[start].beat) / scale
        elif _is_beat_aligned(beat):
            pin_limits[k] = (beat - points[start].beat) / scale

    best: tuple[float, tuple[float, ...]] | None = None

    def walk(k: int, cum: float, dev: float, chosen: list[float]) -> None:
        nonlocal best
        if best is not None and dev > best[0]:
            return
        # 点 k 的位置约束（拍点锚 / 已确立点）在进入 k 时检查：
        # 此处 cum 即点 k 的累积时值（前 k 个间隔之和）。
        limit = pin_limits.get(k)
        if limit is not None and abs(cum - limit) > 1e-6:
            return
        if k == count:
            if abs(cum - span_t) <= DUAL_PIN_SUM_TOLERANCE_T and (
                best is None or dev < best[0]
            ):
                best = (dev, tuple(chosen))
            return
        for value in options[k]:
            chosen.append(value)
            walk(
                k + 1,
                cum + value,
                dev + abs(written[k] - value) + _dual_pin_value_penalty(value),
                chosen,
            )
            chosen.pop()

    walk(0, 0.0, 0.0, [])
    if best is None:
        return None
    snaps: dict[float, float] = {}
    cum_t = 0.0
    moved = False
    for k in range(count + 1):
        point = points[start + k]
        if point.movable:
            target = points[start].beat + cum_t * scale
            if not isclose(point.beat, target, rel_tol=0.0, abs_tol=1e-9):
                moved = True
                snaps[point.beat] = target
        if k < count:
            cum_t += best[1][k]
    if not moved:
        return None
    return snaps


def _scan_dual_pinned(
    points: list[_RhythmPoint],
    claimed: frozenset[int],
    fitted_beats: frozenset[float],
    established: dict[float, float],
) -> tuple[dict[float, float], frozenset[int]]:
    """在模板与通用贪心均未命中的残余中做双端锚定兜底。

    链两端必须落在整拍/半拍上，跨度 ≤ 4 拍、间隔数 ≤ 8；跳过已拟合节拍
    （不与贪心结果冲突），内部已确立点沿用前序阶段目标作相位锚，
    命中最长链后从末点继续。
    """
    snaps: dict[float, float] = {}
    new_claims: set[int] = set()
    total = len(points)
    index = 0
    while index < total:
        if (
            index in claimed
            or points[index].beat in fitted_beats
            or not _is_beat_aligned(points[index].beat)
        ):
            index += 1
            continue
        chosen: tuple[int, dict[float, float]] | None = None
        for end in range(index + 2, min(index + DUAL_PIN_MAX_INTERVALS + 1, total)):
            if end in claimed:
                break
            if points[end].beat - points[index].beat > DUAL_PIN_MAX_SPAN_BEATS:
                break
            if points[end].beat in fitted_beats:
                continue
            if not _is_beat_aligned(points[end].beat):
                continue
            result = _dual_pin_match(points, index, end, established)
            if result is not None:
                chosen = (end, result)  # 保留最长命中
        if chosen is None:
            index += 1
            continue
        end, result = chosen
        snaps.update(result)
        new_claims.update(range(index, end + 1))
        index = end  # 末点共享，链式继续
    return snaps, frozenset(new_claims)


def _fit_time_sequence(
    points: list[_RhythmPoint],
    claimed: frozenset[int] = frozenset(),
    established: dict[float, float] | None = None,
) -> dict[float, float]:
    """Find maximal contiguous fitted runs among sorted unique beat times.

    模板已占用的节拍默认是窗口硬边界：通用拟合（非规则来源）不得跨越占用
    点；规则来源的候选可以跨越，但要求共享点的吸附目标与已确立映射一致
    （例如均匀 24 分段被复合模板部分占用后，规则仍应能整段吸附）。占用点
    的吸附结果不覆盖（mapping 写入时跳过）。
    """
    if len(points) < MIN_INTERVALS + 1:
        return {}

    known = established or {}
    mapping: dict[float, float] = {}
    start = 0
    while start + MIN_INTERVALS < len(points):
        best_end: int | None = None
        best_fit: _Fit | None = None
        crossed_claim = False
        end_limit = min(len(points), start + MAX_SEQUENCE_INTERVALS + 1)
        for end in range(start + MIN_INTERVALS, end_limit):
            if end in claimed:
                crossed_claim = True
            fit = _candidate_division(points, start, end)
            if fit is None:
                continue
            if crossed_claim and (
                not fit.from_rule
                or not _crossed_rule_agrees(points, start, end, fit, known)
            ):
                continue
            best_end, best_fit = end, fit
        if best_end is None or best_fit is None:
            start += 1
            continue
        for index in range(start, best_end + 1):
            if index in claimed or not points[index].movable:
                continue
            grid_index = round((points[index].beat - best_fit.phi) / best_fit.interval)
            mapping[points[index].beat] = best_fit.phi + grid_index * best_fit.interval
        # Reuse the last note as the next run's anchor. Adjacent rhythm runs
        # commonly share a boundary beat, and skipping it can leave the first
        # few approximated notes of the following run unfitted.
        start = best_end
    return mapping


def _crossed_rule_agrees(
    points: list[_RhythmPoint],
    start: int,
    end: int,
    fit: _Fit,
    established: dict[float, float],
) -> bool:
    """规则候选跨越模板占用时，共享点的吸附目标须与已确立映射一致。"""
    for index in range(start, end + 1):
        beat = points[index].beat
        target = established.get(beat)
        if target is None:
            continue
        snapped = fit.phi + round((beat - fit.phi) / fit.interval) * fit.interval
        if abs(snapped - target) > 1e-6:
            return False
    return True


def fit_official_divisions(chart: ChartData) -> int:
    """Fit eligible Tap/Hold starts in-place and return changed Note count.

    Drag and Flick starts may anchor a fitted grid but are never moved. Notes
    sharing one original mapped beat are fitted together, preserving
    simultaneous groups. The chart is mutated only when the caller explicitly
    enables this feature.

    节奏点按 display 拍去重（跨线同刻保留首条线的书写归属），携带判定线
    的 bpm_factor 与本地书写 T。拟合分三个阶段，优先级从高到低：
    1. 复合节奏模板（混合分音官谱写法，谱库普查实证）；
    2. 通用贪心（均匀交错规则表 + 统一网格搜索，带拍点锚定相位）；
    3. 双端锚定乐理兜底（Σ 时值 == 端点跨度的硬约束短链）。
    不变量：书写位置在整拍/半拍上的节拍拟合后保持原位。
    """
    events: dict[float, list[tuple[object, object]]] = defaultdict(list)
    provenance: dict[float, tuple[int, float, float]] = {}
    for line_index, line in enumerate(chart.judge_line_list):
        bpm_factor = float(line.bpm_factor)
        for note in line.notes:
            display_beat = map_line_beat(line, note.start_time_beat)
            if note.type in (1, 2):
                events[display_beat].append((line, note))
            if display_beat not in provenance:
                provenance[display_beat] = (
                    line_index,
                    bpm_factor,
                    note.start_time_beat * 32.0,
                )
    # movable 按拍判定（该拍存在任一 Tap/Hold 即可移动），与 Note 遍历顺序无关
    points = [
        _RhythmPoint(beat, *provenance[beat], movable=beat in events)
        for beat in sorted(provenance)
    ]

    template_snaps, claimed = _scan_composite_templates(points)
    mapping: dict[float, float] = dict(template_snaps)
    greedy_mapping = _fit_time_sequence(points, claimed, template_snaps)
    mapping.update(greedy_mapping)
    # 兜底只避让真实移动过的节拍：恒等映射（吸附前后相同）不构成冲突，
    # 允许以这类点为链端发起双端锚定（如 AT/IN (17,5,5,5) 的 272 整拍）。
    moved_beats = frozenset(
        beat
        for beat, target in greedy_mapping.items()
        if not isclose(beat, target, rel_tol=0.0, abs_tol=1e-9)
    )
    dual_snaps, dual_claimed = _scan_dual_pinned(
        points, claimed, moved_beats, mapping
    )
    mapping.update(dual_snaps)

    changed = 0
    for original_beat, fitted_beat in mapping.items():
        if isclose(original_beat, fitted_beat, rel_tol=0.0, abs_tol=1e-12):
            continue
        for line, note in events.get(original_beat, ()):
            note.start_time_beat = fitted_beat / float(line.bpm_factor)
            changed += 1
    return changed


__all__ = ["fit_official_divisions"]
