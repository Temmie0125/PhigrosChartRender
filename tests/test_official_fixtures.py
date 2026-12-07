"""官谱节奏写法 fixture 测试：附点链与多 BPM 精确分音。

两个合成官谱分别复刻真实谱面的典型写法（不引用任何外部谱面路径）：
- dotted_official.json：单线每拍 (12, 12, 8)T = 附点16+附点16+16分循环
  （STARGAZERS 374-378 拍结构）。附点是精确书写时值，拟合不得移动，
  标记应输出 "16. 16. 16"。
- multibpm_official.json：双线（186 / 232.5 = ×1.25）协作写出精确的
  "16 16 20 20 40" 序列（STARGAZERS 386-388 拍结构）。0.8 系数线上
  书写 16 分 sounding 为精确 20 分，全部区间都是精确边界，
  拟合不得移动（旧实现会吸附到 division-39 伪网格，标签 19/39/17）。
"""

from pathlib import Path

import pytest

from rpe_render.chart_parser import parse_chart
from rpe_render.division_fit import fit_official_divisions
from rpe_render.marker_renderer import compute_interval_markers
from rpe_render.models import NoteRenderInfo
from rpe_render.timeline import map_line_beat

FIXTURES = Path(__file__).parent / "fixtures"


def _tap_infos(chart, lo: float = 0.0, hi: float = float("inf")) -> list[NoteRenderInfo]:
    """按渲染管线的映射方式构造 Tap/Hold 渲染信息（拍 = display 拍）。"""
    infos = []
    for line in chart.judge_line_list:
        for note in line.notes:
            beat = map_line_beat(line, note.start_time_beat)
            if lo <= beat <= hi and note.type in (1, 2):
                infos.append(
                    NoteRenderInfo(
                        note=note,
                        true_x=0.0,
                        beat=beat,
                        end_beat=beat,
                        is_multitap=False,
                        judge_line_name=line.name,
                        column=0,
                        x_pixel=0.0,
                        y_pixel=0.0,
                        y_pixel_end=0.0,
                    )
                )
    return infos


def test_dotted_official_chain_unfitted_and_labeled():
    chart = parse_chart(FIXTURES / "dotted_official.json")
    assert fit_official_divisions(chart) == 0
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx([t / 32 for t in (0, 12, 24, 32, 44, 56, 64, 76, 88, 96, 108, 120, 128)])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["16.", "16.", "16"] * 4


def test_multibpm_official_exact_run_unfitted_and_labeled():
    chart = parse_chart(FIXTURES / "multibpm_official.json")
    assert fit_official_divisions(chart) == 0
    beats = sorted(
        {
            round(map_line_beat(line, n.start_time_beat), 9)
            for line in chart.judge_line_list
            for n in line.notes
        }
    )
    assert beats == pytest.approx([0.0, 0.25, 0.5, 0.7, 0.9, 1.0, 1.25, 1.5, 1.7, 1.9, 2.0])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["16", "16", "20", "20", "40"] * 2


# ==================== 复合节奏模板 / 拍点锚定 / 双附点 / 乐理兜底 ====================
# 以下 fixture 均为合成官谱（不引用外部谱面路径），复刻人工验收发现的真实
# 写法：混合分音复合型、"表面等距"首音前移、精确双附点串、乐理兜底链。


def test_composite_24_24_12_12_fitted_and_labeled():
    """每拍 (6,6,10,10)T = 24分三连音+12分：模板整段吸附，Drag-only 拍点不动。"""
    chart = parse_chart(FIXTURES / "composite_24_24_12.json")
    assert fit_official_divisions(chart) == 6
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx(
        [0.0, 1 / 6, 1 / 3, 2 / 3, 1.0, 2.0, 2 + 1 / 6, 2 + 1 / 3, 2 + 2 / 3, 3.0]
    )
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["24", "24", "12", "24", "24", "12"]


def test_composite_16_48_12_12_fitted_and_labeled():
    """(8,3,10,11)T = 16,48,12,12：3T 是 48 分（1/12 拍）的粗糙书写。"""
    chart = parse_chart(FIXTURES / "composite_16_48_12_12.json")
    assert fit_official_divisions(chart) == 2
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx([0.0, 0.25, 1 / 3, 2 / 3, 1.0])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["16", "48", "12", "12"]


def test_shifted_tenth_run_end_pinned_and_labeled():
    """首 Tap 前移 1T 的表面等距 10 分音：整拍尾点锚定相位，还原真实节奏。"""
    chart = parse_chart(FIXTURES / "shifted_tenth_official.json")
    assert fit_official_divisions(chart) == 5
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx([2.0, 2.4, 2.8, 3.2, 3.6, 4.0])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["10", "10", "10", "10", "10"]


def test_exact_double_dotted_run_not_fitted_and_labeled():
    """精确双附点 16 分串（14T）夹在整拍之间：拟合不得移动，标签 "16.."。"""
    chart = parse_chart(FIXTURES / "double_dotted_official.json")
    assert fit_official_divisions(chart) == 0
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx([t / 32 for t in (0, 8, 22, 36, 50, 64, 72)])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == ["16", "16..", "16..", "16..", "16..", "16"]


def test_septuplet_chain_dual_pin_fitted_without_labels():
    """(37,15,4,8)T = 24/7分+8分+24分+24分：双端整拍兜底，Drag/Flick 不动。

    修正后首间隔 7/6 拍、次间隔 1/2 拍均超标记阈值，该段不再产生任何标签。
    """
    chart = parse_chart(FIXTURES / "septuplet_chain_official.json")
    assert fit_official_divisions(chart) == 2
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    # 链理想解: (24/7分, 8分, 24分, 24分) → Tap3 = 7/6 + 1/2 = 5/3
    assert beats == pytest.approx([0.0, 7 / 6, 5 / 3, 58 / 32, 2.0])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart))]
    assert labels == []


def test_composite_24_32_32_fitted_with_native_pins():
    """(5,4,4)T = 24,32,32：精确 4T 成员作相位锚不动，5T 成员吸附到 1/6 网格。"""
    chart = parse_chart(FIXTURES / "composite_24_32_32.json")
    assert fit_official_divisions(chart) == 1
    beats = [
        map_line_beat(line, n.start_time_beat) for line in chart.judge_line_list
        for n in line.notes
    ]
    assert beats == pytest.approx([5 / 6, 1.0, 9 / 8, 5 / 4, 1.5])
    labels = [m[2] for m in compute_interval_markers(_tap_infos(chart, lo=0.8, hi=1.3))]
    assert labels == ["24", "32", "32"]
