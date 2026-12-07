"""官谱库节奏提示质量普查（开发工具，不参与运行时）。

对指定目录下的全部官谱 JSON 执行分音拟合并统计：
- 非乐理标签数：interval_label 输出不在乐理刻度集合中的间隔标记
- 拍点移动违规数：书写位置在整拍/半拍上的 Tap/Hold 拟合后发生移动
  （拟合不变量：拍点骨架不得移动）

用法：
    python tools/library_rhythm_harness.py <chart_dir> [--top 20]

基线（2026-12 旧代码）：1093 谱 / 非乐理标签 969（88 谱）/ 拍点违规 593（66 谱）。
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from rpe_render.chart_parser import parse_chart  # noqa: E402
from rpe_render.division_fit import fit_official_divisions  # noqa: E402
from rpe_render.marker_renderer import interval_label  # noqa: E402
from rpe_render.models import NoteRenderInfo  # noqa: E402
from rpe_render.timeline import map_line_beat  # noqa: E402

STANDARD_LABELS = {
    "3", "4", "5", "6", "7", "8", "10", "12", "16", "20", "24", "32", "48", "64",
    "128",
    "8.", "16.", "32.", "64.",
    "8..", "16..", "32..", "64..",
}


def survey(chart_dir: str, top: int) -> int:
    files = sorted(glob.glob(os.path.join(chart_dir, "**", "*.json"), recursive=True))
    parsed = 0
    total_bad = 0
    charts_bad = 0
    total_pin = 0
    charts_pin = 0
    label_counter: Counter[str] = Counter()
    worst: list[tuple[int, str]] = []

    for path in files:
        try:
            chart = parse_chart(path)
        except Exception:
            continue
        if not chart.is_official:
            continue
        parsed += 1
        before: dict[int, float] = {}
        for line in chart.judge_line_list:
            for note in line.notes:
                if note.type in (1, 2):
                    before[id(note)] = map_line_beat(line, note.start_time_beat)
        fit_official_divisions(chart)

        infos: list[NoteRenderInfo] = []
        moved_pin = 0
        for line in chart.judge_line_list:
            for note in line.notes:
                if note.type not in (1, 2):
                    continue
                beat0 = before[id(note)]
                beat1 = map_line_beat(line, note.start_time_beat)
                if (
                    abs(beat0 - round(beat0 * 2) / 2) <= 1e-9
                    and abs(beat1 - beat0) > 1e-9
                ):
                    moved_pin += 1
                infos.append(
                    NoteRenderInfo(
                        note=note,
                        true_x=0.0,
                        beat=beat1,
                        end_beat=beat1,
                        is_multitap=False,
                        judge_line_name=line.name,
                        column=0,
                        x_pixel=0.0,
                        y_pixel=0.0,
                        y_pixel_end=0.0,
                    )
                )
        bad_count = 0
        ordered = sorted(infos, key=lambda info: (info.beat, info.column))
        for index in range(1, len(ordered)):
            interval = ordered[index].beat - ordered[index - 1].beat
            if 0 < interval <= 0.49:
                label = interval_label(interval)
                if label not in STANDARD_LABELS:
                    bad_count += 1
                    label_counter[label] += 1
        total_bad += bad_count
        charts_bad += bad_count > 0
        total_pin += moved_pin
        charts_pin += moved_pin > 0
        if bad_count or moved_pin:
            worst.append((bad_count + moved_pin, os.path.basename(path)))

    worst.sort(reverse=True)
    print(f"parsed={parsed}")
    print(f"非乐理标签={total_bad} (涉及{charts_bad}谱)")
    print(f"拍点移动违规={total_pin} (涉及{charts_pin}谱)")
    print("非乐理标签分布:", dict(label_counter.most_common(10)))
    print(f"影响最多谱面 top{top}:")
    for count, name in worst[:top]:
        print(f"  {count:5d}  {name}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="官谱库节奏提示质量普查")
    parser.add_argument("chart_dir", help="官谱 JSON 目录")
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()
    return survey(args.chart_dir, args.top)


if __name__ == "__main__":
    raise SystemExit(main())
