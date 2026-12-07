"""RHYTHM_OVERRIDES 人工覆盖：schema 校验、位置覆盖与 labels_only。"""

import pytest

from rpe_render.chart_parser import parse_chart
from rpe_render.marker_renderer import compute_interval_markers
from rpe_render.models import ChartData, NoteData, NoteRenderInfo
from rpe_render.rhythm_overrides import (
    apply_position_overrides,
    normalize_overrides,
    resolve_label_overrides,
)
from rpe_render.timeline import map_line_beat

FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"


def _tap_infos(chart):
    infos = []
    for line in chart.judge_line_list:
        for n in line.notes:
            if n.type in (1, 2):
                beat = map_line_beat(line, n.start_time_beat)
                infos.append(
                    NoteRenderInfo(
                        note=n,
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


def test_normalize_rejects_invalid_entries():
    entries = normalize_overrides(
        [
            {"beat_range": [10, 5], "mode": "pattern", "divisions": [24]},  # 起 >= 止
            {"beat_range": [0, 1], "mode": "unknown", "divisions": [24]},
            {"beat_range": [0, 1], "mode": "pattern"},  # 缺 divisions
            {"beat_range": [0, 1], "mode": "division", "division": 0},
            {"beat_range": [0, 1], "mode": "positions", "beats": []},
            "not-a-dict",
            {"beat_range": [0, 1], "mode": "labels_only", "divisions": [24]},
        ]
    )
    assert len(entries) == 1
    assert entries[0]["mode"] == "labels_only"


def test_pattern_override_moves_taps_chained():
    line = type(
        "L",
        (),
        {
            "bpm_factor": 1.0,
            "name": "line",
            "notes": [
                NoteData(type=1, start_time_beat=t, end_time_beat=t, position_x=0.0)
                for t in (0.0, 0.1875, 0.375, 0.6875, 1.0)
            ],
        },
    )()
    chart = ChartData([], type("M", (), {"name": "", "song": ""})(), [], [line])
    entries = normalize_overrides(
        [
            {
                "beat_range": [0.0, 1.0],
                "mode": "pattern",
                "divisions": [24, 24, 12, 12],
            }
        ]
    )
    apply_position_overrides(chart, entries)
    assert [n.start_time_beat for n in line.notes] == pytest.approx(
        [0.0, 1 / 6, 1 / 3, 2 / 3, 1.0]
    )


def test_pattern_override_rejected_on_count_mismatch():
    line = type(
        "L",
        (),
        {
            "bpm_factor": 1.0,
            "name": "line",
            "notes": [
                NoteData(type=1, start_time_beat=t, end_time_beat=t, position_x=0.0)
                for t in (0.0, 0.1875, 1.0)
            ],
        },
    )()
    chart = ChartData([], type("M", (), {"name": "", "song": ""})(), [], [line])
    before = [n.start_time_beat for n in line.notes]
    entries = normalize_overrides(
        [{"beat_range": [0.0, 1.0], "mode": "pattern", "divisions": [24]}]
    )
    apply_position_overrides(chart, entries)
    assert [n.start_time_beat for n in line.notes] == before


def test_labels_only_changes_labels_not_positions():
    chart = parse_chart(FIXTURES / "double_dotted_official.json")
    entries = normalize_overrides(
        [
            {
                "beat_range": [8 / 32, 72 / 32],
                "mode": "labels_only",
                "divisions": [20, 20, 20, 20, 20],
            }
        ]
    )
    before = [n.start_time_beat for n in chart.judge_line_list[0].notes]
    labels = resolve_label_overrides(chart, entries)
    apply_position_overrides(chart, entries)
    after = [n.start_time_beat for n in chart.judge_line_list[0].notes]
    assert before == after  # 位置不动
    markers = compute_interval_markers(_tap_infos(chart), label_overrides=labels)
    override_labels = [
        m[2] for m in markers if 8 / 32 <= m[0] <= 72 / 32
    ]
    assert override_labels == ["20", "20", "20", "20", "20"]
    # 区间外标签不受影响
    outside = [m[2] for m in markers if m[0] < 8 / 32]
    assert outside == ["16"]


def test_chart_name_mismatch_skips_entry():
    chart = parse_chart(FIXTURES / "composite_16_48_12_12.json")
    before = [n.start_time_beat for n in chart.judge_line_list[0].notes]
    entries = normalize_overrides(
        [
            {
                "chart": "不存在的谱面名",
                "beat_range": [0.0, 1.0],
                "mode": "pattern",
                "divisions": [16, 16, 16, 16],
            }
        ]
    )
    apply_position_overrides(chart, entries)
    assert [n.start_time_beat for n in chart.judge_line_list[0].notes] == before
