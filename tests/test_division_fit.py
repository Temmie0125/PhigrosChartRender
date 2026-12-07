from types import SimpleNamespace

import pytest

from rpe_render.chart_parser import parse_chart
from rpe_render.division_fit import fit_official_divisions
from rpe_render.models import ChartData, NoteData
from rpe_render.timeline import map_line_beat


def note(note_type: int, beat: float) -> NoteData:
    return NoteData(
        type=note_type,
        start_time_beat=beat,
        end_time_beat=beat,
        position_x=0.0,
    )


def test_fits_three_intervals_to_twelfth():
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 11 / 32, 21 / 32, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 3, 2 / 3, 1.0]
    )


def test_native_power_of_two_division_is_unchanged():
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 0.25, 0.5, 0.75, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 0


def test_multibpm_exact_divisions_not_fitted():
    """多 BPM 线精确写出的整数分音不被近似窗口吸附。

    STARGAZERS 386-388 拍的结构：基准线（factor=1）写精确 16 分（0.25 拍），
    0.8 系数线（bpm=base×1.25）写精确 20 分（display 0.2 拍）；合并后的
    "16 16 20 20 40" 序列全部是精确分音边界，拟合必须保持原位
    （旧实现只认 2 幂边界，会把整段吸附到 division-39 伪网格，标签
    退化为 19/39/17）。
    """
    base = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 0.25)],
    )
    scaled = SimpleNamespace(
        bpm_factor=0.8,
        # 本地拍 = display / 0.8；书写 T 间隔为 8T（精确书写 16 分）
        notes=[note(1, value) for value in (0.625, 0.875, 1.125, 1.25)],
    )
    chart = ChartData([], SimpleNamespace(), [], [base, scaled])
    assert fit_official_divisions(chart) == 0
    assert [n.start_time_beat for n in scaled.notes] == pytest.approx(
        [0.625, 0.875, 1.125, 1.25]
    )
    assert [n.start_time_beat for n in base.notes] == pytest.approx([0.0, 0.25])


def test_single_line_pow2_intervals_still_exact_boundaries():
    """f=1 时精确判定与旧 2 幂判定等价：16 分+20 分交错近似混合段仍正常。

    16 分（精确边界）后接 (11,10,11)T 的 12 分交错近似：近似段独立成窗，
    吸附到均匀 1/3 拍；精确段保持原位。
    """
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, 0.0),
            note(1, 0.25),
            note(1, 0.5),
            note(1, 0.5 + 11 / 32),
            note(1, 0.5 + 21 / 32),
            note(1, 1.5),
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 0.25, 0.5, 0.5 + 1 / 3, 0.5 + 2 / 3, 1.5]
    )


def test_drag_and_flick_are_not_fitted():
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(kind, value) for kind, value in ((3, 0.0), (3, 11 / 32), (3, 21 / 32), (4, 1.0))],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    before = [n.start_time_beat for n in line.notes]
    assert fit_official_divisions(chart) == 0
    assert [n.start_time_beat for n in line.notes] == before


def test_at_chart_221_to_232_fits_to_24th():
    chart = parse_chart("chart/AT.json")
    before = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type == 1 and 221 <= map_line_beat(line, item.start_time_beat) <= 232
        }
    )
    fit_official_divisions(chart)
    after = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type == 1 and 221 <= map_line_beat(line, item.start_time_beat) <= 232
        }
    )
    assert len(before) == len(after) == 67
    assert after == pytest.approx([221 + index / 6 for index in range(67)])


def test_rrharil_keeps_division_boundaries_stable():
    chart = parse_chart("chart/Rrharil.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type == 1 and 388 <= map_line_beat(line, item.start_time_beat) <= 391.5
        }
    )
    intervals = [values[index + 1] - values[index] for index in range(len(values) - 1)]
    assert intervals == pytest.approx(
        [1 / 4, 1 / 4] + [1 / 6] * 6 + [1 / 8] * 8 + [1 / 6] * 6
    )


def test_opia_special_tenth_division():
    chart = parse_chart("chart/opia.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type == 1 and 365 <= map_line_beat(line, item.start_time_beat) <= 367
        }
    )
    assert values == pytest.approx([365 + index * 0.4 for index in range(6)])


def test_der_schneid_mixed_twelfth_and_twenty_fourth_divisions():
    chart = parse_chart("chart/DerSchneid.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type in (1, 2)
            and 284 <= map_line_beat(line, item.start_time_beat) <= 292
        }
    )
    grid_indices = [
        0, 2, 4, 6, 8, 10, 12, 13, 14, 15, 16, 18, 20, 22, 24, 25,
        26, 28, 30, 31, 32, 34, 36, 37, 38, 40, 42, 43, 44, 45, 46, 47,
    ]
    assert values == pytest.approx([284 + index / 6 for index in grid_indices])


def test_der_schneid_flick_anchors_following_twelfth_division():
    chart = parse_chart("chart/DerSchneid.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type in (1, 2, 3)
            and 376 <= map_line_beat(line, item.start_time_beat) <= 378
        }
    )
    assert values == pytest.approx([376 + index / 3 for index in range(7)])


def test_doll_twelfth_twenty_fourth_native_eighth_transition():
    chart = parse_chart("chart/db Doll.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type in (1, 2)
            and 184 <= map_line_beat(line, item.start_time_beat) <= 185
        }
    )
    assert values == pytest.approx([184.0, 184 + 1 / 3, 184.5, 185.0])


def test_doll_twenty_fourth_before_integer_after_correct_twelfth():
    chart = parse_chart("chart/db Doll.json")
    fit_official_divisions(chart)
    values = sorted(
        {
            map_line_beat(line, item.start_time_beat)
            for line in chart.judge_line_list
            for item in line.notes
            if item.type in (1, 2)
            and 82 <= map_line_beat(line, item.start_time_beat) <= 83
        }
    )
    assert values == pytest.approx([82.0, 82 + 1 / 3, 82 + 5 / 6, 83.0])


# ==================== 官谱 1/32 交错规则预检 ====================


def test_rule_sloppy_twelfth_variant_fitted():
    """(12,9,11)/(11,9,12)T 手写粗糙 12 分吸附到均匀 1/3 拍（ハテ line19 等）。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, value)
            for value in (0.0, 12 / 32, 21 / 32, 1.0, 44 / 32, 53 / 32, 2.0)
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 4
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 3, 2 / 3, 1.0, 4 / 3, 5 / 3, 2.0]
    )


def test_rule_quintuplet_tenth_fitted():
    """(13,13,12,13,13)T 每 2 拍 = 10 分六连音，吸附到 0.4 拍步长（opia）。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, value)
            for value in (0.0, 13 / 32, 26 / 32, 38 / 32, 51 / 32, 2.0)
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 4
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 0.4, 0.8, 1.2, 1.6, 2.0]
    )


def test_rule_twentyfourth_fitted():
    """(5,6,5)T = 24 分交错，吸附到 1/6 拍步长。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 5 / 32, 11 / 32, 0.5)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 6, 1 / 3, 0.5]
    )


def test_rule_sixth_fitted():
    """(21,22,21)T = 6 分交错，吸附到 2/3 拍步长。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 21 / 32, 43 / 32, 2.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 2 / 3, 4 / 3, 2.0]
    )


def test_rule_fitted_on_scaled_line_uses_display_grid():
    """非 1 系数线上的规则命中按 display 拍吸附，写回本地拍。"""
    line = SimpleNamespace(
        bpm_factor=0.8,
        notes=[note(1, value) for value in (0.0, 11 / 32, 21 / 32, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    # display 网格 m/3×0.8 写回本地拍 = m/3（除以 0.8）
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 3, 2 / 3, 1.0]
    )


def test_rule_rejects_native_member_syncopation():
    """(12,8,12)T 附点+16分+附点切分含原生 8T，不是近似写法，不得吸附。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 12 / 32, 20 / 32, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 0


def test_dotted_chain_not_fitted():
    """每拍 (12,12,8)T 附点循环（STARGAZERS 374-378 型）保持原位。"""
    times = []
    for bar in range(4):
        base = bar * 32
        times += [base, base + 12, base + 24, base + 32]
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (t / 32 for t in times)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 0
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [t / 32 for t in times]
    )


def test_rule_table_positive_and_negative_matches():
    """规则表正/负例（含原生成员拒绝与混合节奏拒绝）。"""
    from rpe_render.division_fit import _official_rule_division

    # 正例：官谱普查实证的纯交错模式（相位无关）
    assert _official_rule_division([11.0, 10.0, 11.0]) == 12
    assert _official_rule_division([11.0, 9.0, 12.0]) == 12
    assert _official_rule_division([12.0, 9.0, 11.0]) == 12
    assert _official_rule_division([5.0, 6.0, 5.0]) == 24
    assert _official_rule_division([21.0, 22.0, 21.0]) == 6
    assert _official_rule_division([13.0, 13.0, 12.0, 13.0, 13.0]) == 10
    assert _official_rule_division([13.0, 13.0, 13.0, 13.0, 13.0]) == 10
    assert _official_rule_division([6.0, 7.0, 6.0, 7.0, 6.0]) == 20
    # 负例：含原生 2 幂成员（附点切分）不参与匹配
    assert _official_rule_division([12.0, 8.0, 12.0]) is None
    assert _official_rule_division([12.0, 12.0, 8.0]) is None
    assert _official_rule_division([12.0, 12.0, 12.0, 12.0]) is None
    # 负例：混合节奏（隐含 2 幂或非表内分音）不命中
    assert _official_rule_division([11.0, 5.0, 11.0, 5.0]) is None
    assert _official_rule_division([11.0, 10.0, 11.0, 8.0]) is None


def test_drag_only_beat_fits_taps_but_drag_stays():
    """窗口含仅 Drag 占据的节拍不再整体拒绝：Tap 吸附到网格，Drag 保持原位。

    拟合只移动 Tap/Hold；不可移动节拍不参与吸附也不设限（拖键/滑键的
    可玩时值以谱面书写值为准）。同一拍上 Tap 移动、Drag 不动的既有行为
    见 test_rule_fires_when_drag_shares_beat_with_tap。
    """
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, 0.0),
            note(4, 12 / 32),  # Drag：只锚定不移动
            note(1, 21 / 32),
            note(1, 1.0),
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 1
    drag = line.notes[1]
    assert drag.start_time_beat == 12 / 32
    taps = [n for n in line.notes if n.type == 1]
    assert [n.start_time_beat for n in taps] == pytest.approx([0.0, 2 / 3, 1.0])


def test_rule_fires_when_drag_shares_beat_with_tap():
    """Drag 与 Tap 同刻时该拍可移动：仅 Tap 被吸附，Drag 保持原位。"""
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, 0.0),
            note(4, 12 / 32),
            note(1, 12 / 32),
            note(1, 21 / 32),
            note(1, 1.0),
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 2
    taps = [n for n in line.notes if n.type == 1]
    assert [n.start_time_beat for n in taps] == pytest.approx([0.0, 1 / 3, 2 / 3, 1.0])
    drag = line.notes[1]
    assert drag.start_time_beat == 12 / 32


# ==================== 拍点锚定 / 复合模板 / 双端兜底 ====================


def test_uniform_rule_crosses_composite_claim_when_agreeing():
    """均匀 24 分段被复合模板部分占用后，规则仍应整段吸附（263 拍型）。

    (5,5,5,5)+12T：模板命中尾段 (5,5,12)，规则命中整段 (5,5,5,5)；共享点
    吸附目标一致时规则窗口跨越模板占用，否则头部 5T 间隔将失配。
    """
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (0.0, 5 / 32, 10 / 32, 15 / 32, 20 / 32, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 4
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 6, 1 / 3, 1 / 2, 2 / 3, 1.0]
    )


def test_generic_rejects_half_integer_disguise_on_odd_division():
    """均匀 12T（双附点 16 分）链不得吸附到奇数除数全偶步长的伪网格。

    窗口中部整拍/半拍锚（48T = 1.5 拍）会把锚点相对偏差对半分摊，使
    division-21 全 2 步（等效 10.5 分音）重新可达；该读法非真实节奏。
    """
    times = [0, 12, 24, 36, 48, 60, 72, 84, 96]
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, value) for value in (t / 32 for t in times)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 0
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [t / 32 for t in times]
    )


def test_multiline_same_factor_rule_fires():
    """同一乐句跨判定线（factor 相同）时规则预检仍然生效（507 拍型）。"""
    line_a = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, 0.0), note(1, 12 / 32)],
    )
    line_b = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, 21 / 32), note(1, 1.0)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line_a, line_b])
    assert fit_official_divisions(chart) == 2
    assert [n.start_time_beat for n in line_a.notes] == pytest.approx(
        [0.0, 1 / 3]
    )
    assert [n.start_time_beat for n in line_b.notes] == pytest.approx(
        [2 / 3, 1.0]
    )


def test_multiline_different_factor_rule_still_rejected():
    """跨线但 factor 不同：书写 T 比较失效，规则预检不得命中。"""
    line_a = SimpleNamespace(
        bpm_factor=1.0,
        notes=[note(1, 0.0), note(1, 12 / 32)],
    )
    line_b = SimpleNamespace(
        bpm_factor=0.8,
        notes=[note(1, 21 / 32 / 0.8), note(1, 1.0 / 0.8)],
    )
    chart = ChartData([], SimpleNamespace(), [], [line_a, line_b])
    before_a = [n.start_time_beat for n in line_a.notes]
    fit_official_divisions(chart)
    assert [n.start_time_beat for n in line_a.notes] == before_a


def test_beat_aligned_points_never_move_under_template_crossing():
    """拍点不变量：整拍/半拍书点在任何阶段的吸附后保持原位。

    拍点上的 Drag-only 节拍既不被移动，也作为相位锚参与链式吸附。
    """
    line = SimpleNamespace(
        bpm_factor=1.0,
        notes=[
            note(1, 0.0),
            note(1, 6 / 32),
            note(1, 12 / 32),
            note(1, 22 / 32),
            note(4, 1.0),  # Drag-only 整拍：锚定相位且不移动
        ],
    )
    chart = ChartData([], SimpleNamespace(), [], [line])
    assert fit_official_divisions(chart) == 3
    drag = line.notes[4]
    assert drag.start_time_beat == 1.0
    taps = [n for n in line.notes if n.type == 1]
    assert [n.start_time_beat for n in taps] == pytest.approx(
        [0.0, 1 / 6, 1 / 3, 2 / 3]
    )


def test_dual_pin_fallback_requires_exact_span_sum():
    """双端锚定兜底的跨度硬约束：Σ 乐理时值必须精确等于端点跨度。"""
    from rpe_render.division_fit import _dual_pin_match, _RhythmPoint

    # (37,15,6,6)T：唯一精确和为 (128/3, 16, 32/6, 32/6)T = 2 拍
    pts = [
        _RhythmPoint(0.0, 0, 1.0, 0.0, True),
        _RhythmPoint(37 / 32, 0, 1.0, 37.0, True),
        _RhythmPoint(52 / 32, 0, 1.0, 52.0, True),
        _RhythmPoint(58 / 32, 0, 1.0, 58.0, False),
        _RhythmPoint(2.0, 0, 1.0, 64.0, False),
    ]
    snaps = _dual_pin_match(pts, 0, 4)
    assert snaps is not None
    assert snaps[37 / 32] == pytest.approx(7 / 6)
    assert snaps[52 / 32] == pytest.approx(5 / 3)
    # 不可移动节拍不出现在吸附映射中
    assert 58 / 32 not in snaps

    # 改变端点跨度后同一时值组合不再精确求和 → 不命中
    pts_bad = [
        pts[0],
        pts[1],
        pts[2],
        pts[3],
        _RhythmPoint(2.03125, 0, 1.0, 65.0, False),
    ]
    assert _dual_pin_match(pts_bad, 0, 4) is None
