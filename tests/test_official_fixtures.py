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
