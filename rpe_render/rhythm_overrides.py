"""节奏提示人工覆盖：按"谱面 + display 拍区间"覆盖拟合位置或标签。

用于自动拟合无法对应谱师意图的个别段落（人工判读后手搓修正），也用于
labels_only 场景（渲染图上微小间隔视觉不可分，仅修正提示文字、不移动
Note）。谱面与拍号完全由配置数据驱动，算法不写死任何谱面路径/拍号。

配置来源（优先级：CLI --rhythm-overrides 文件 > render_config.json 的
RHYTHM_OVERRIDES > 无覆盖）：

.. code-block:: json

    [
      {
        "chart": "可选；与 META.name / META.song 精确匹配，不匹配则跳过",
        "beat_range": [267.625, 270.84375],  # 闭区间 [起, 止]，含尾点
        "mode": "pattern",
        "divisions": [24, 24, 10, 10, 10, 10, 10, 20, 20, 20, 20]
      },
      {
        "beat_range": [283.0, 285.0],
        "mode": "labels_only",
        "divisions": [16, 16, 16, 16, 16]
      }
    ]

- ``pattern``：区间内相邻 Tap/Hold 间隔按 ``divisions`` 逐个链式吸附
  （相位自动延续，起点 = ``anchor_beat`` 或区间首拍）；
- ``division``：区间整体吸附到 ``4/division`` 拍的均匀网格；
- ``positions``：``beats`` 逐 Note 给出绝对 display 拍；
- ``labels_only``：只改时值间隔标记文字，不动 Note 位置。

校验失败的条目告警并跳过，不中断渲染。
"""

from __future__ import annotations

import logging
from math import isclose

from .models import ChartData, JudgeLineData, NoteData
from .timeline import map_line_beat

logger = logging.getLogger("rpe_render")

VALID_MODES = ("pattern", "division", "positions", "labels_only")


def _warn_invalid(entry_index: int, reason: str) -> None:
    logger.warning("RHYTHM_OVERRIDES 第 %d 条被忽略: %s", entry_index + 1, reason)


def normalize_overrides(raw: object) -> tuple[dict, ...]:
    """校验并归一化覆盖条目；非法条目告警跳过，返回合法条目元组。"""
    if raw is None:
        return ()
    entries = raw if isinstance(raw, (list, tuple)) else [raw]
    valid: list[dict] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            _warn_invalid(index, "条目必须是对象")
            continue
        beat_range = entry.get("beat_range")
        if (
            not isinstance(beat_range, (list, tuple))
            or len(beat_range) != 2
            or not all(isinstance(v, (int, float)) for v in beat_range)
            or not beat_range[0] < beat_range[1]
        ):
            _warn_invalid(index, "beat_range 必须是 [起, 止) 且起 < 止")
            continue
        mode = entry.get("mode", "pattern")
        if mode not in VALID_MODES:
            _warn_invalid(index, f"mode 必须是 {VALID_MODES} 之一")
            continue
        divisions = entry.get("divisions")
        if mode in ("pattern", "labels_only") and (
            not isinstance(divisions, (list, tuple))
            or not divisions
            or not all(isinstance(v, int) and v >= 1 for v in divisions)
        ):
            _warn_invalid(index, f"{mode} 模式需要非空的 divisions 整数列表（≥1）")
            continue
        if mode == "division":
            division = entry.get("division")
            if not isinstance(division, int) or division < 1:
                _warn_invalid(index, "division 模式需要整数 division（≥1）")
                continue
        if mode == "positions":
            beats = entry.get("beats")
            if (
                not isinstance(beats, (list, tuple))
                or not beats
                or not all(isinstance(v, (int, float)) for v in beats)
            ):
                _warn_invalid(index, "positions 模式需要非空的 beats 数值列表")
                continue
        valid.append(entry)
    return tuple(valid)


def _chart_matches(chart: ChartData, entry: dict) -> bool:
    name = entry.get("chart")
    if name is None:
        return True
    return str(name) in {chart.meta.name, chart.meta.song}


def _taps_in_range(
    chart: ChartData, lo: float, hi: float
) -> list[tuple[JudgeLineData, NoteData, float]]:
    """区间 [lo, hi]（闭区间）内的 Tap/Hold，按 display 拍排序（跨线合并）。

    闭区间语义贴合手写覆盖的直觉（"从 A 拍到 B 拍"）：模式尾点本身就是
    节奏链的终点，必须包含在区间内参与吸附。
    """
    collected: list[tuple[JudgeLineData, NoteData, float]] = []
    for line in chart.judge_line_list:
        for note in line.notes:
            if note.type not in (1, 2):
                continue
            beat = map_line_beat(line, note.start_time_beat)
            if lo <= beat <= hi:
                collected.append((line, note, beat))
    collected.sort(key=lambda item: item[2])
    return collected


def apply_position_overrides(chart: ChartData, overrides: tuple[dict, ...]) -> None:
    """应用 pattern / division / positions 位置覆盖（原地改写 Tap/Hold 本地拍）。"""
    for index, entry in enumerate(overrides):
        if entry.get("mode") == "labels_only":
            continue
        if not _chart_matches(chart, entry):
            continue
        lo, hi = entry["beat_range"]
        collected = _taps_in_range(chart, lo, hi)
        if not collected:
            _warn_invalid(index, "区间内没有 Tap/Hold")
            continue
        # 同刻多押共享目标位置：按去重后的节奏点序列处理
        distinct: list[tuple[float, list[tuple[JudgeLineData, NoteData]]]] = []
        for line, note, beat in collected:
            if distinct and isclose(distinct[-1][0], beat, rel_tol=0.0, abs_tol=1e-9):
                distinct[-1][1].append((line, note))
            else:
                distinct.append((beat, [(line, note)]))
        beats = [item[0] for item in distinct]
        mode = entry["mode"]

        if mode == "pattern":
            divisions = entry["divisions"]
            if len(divisions) != len(beats) - 1:
                _warn_invalid(
                    index,
                    f"divisions 数量({len(divisions)})与区间间隔数({len(beats) - 1})不符",
                )
                continue
            anchor = entry.get("anchor_beat", beats[0])
            targets = [float(anchor)]
            for division in divisions:
                targets.append(targets[-1] + 4.0 / division)
        elif mode == "division":
            division = entry["division"]
            step = 4.0 / division
            anchor = entry.get("anchor_beat", beats[0])
            targets = [
                anchor + round((beat - anchor) / step) * step for beat in beats
            ]
        else:  # positions
            positions = entry["beats"]
            if len(positions) != len(beats):
                _warn_invalid(
                    index,
                    f"beats 数量({len(positions)})与区间 Tap/Hold 拍点数({len(beats)})不符",
                )
                continue
            targets = [float(value) for value in positions]

        for (_, members), target in zip(distinct, targets):
            for line, note in members:
                note.start_time_beat = target / float(line.bpm_factor)
        logger.info(
            "RHYTHM_OVERRIDES 第 %d 条已应用（%s 模式，%d 个拍点）",
            index + 1,
            mode,
            len(beats),
        )


def resolve_label_overrides(
    chart: ChartData, overrides: tuple[dict, ...]
) -> dict[float, str]:
    """labels_only 覆盖 → {间隔起点拍: 标签} 映射（仅改标记文字）。"""
    labels: dict[float, str] = {}
    for index, entry in enumerate(overrides):
        if entry.get("mode") != "labels_only":
            continue
        if not _chart_matches(chart, entry):
            continue
        lo, hi = entry["beat_range"]
        collected = _taps_in_range(chart, lo, hi)
        if not collected:
            _warn_invalid(index, "区间内没有 Tap/Hold")
            continue
        beats: list[float] = []
        for _, _, beat in collected:
            if not beats or not isclose(beats[-1], beat, rel_tol=0.0, abs_tol=1e-9):
                beats.append(beat)
        divisions = entry["divisions"]
        if len(divisions) != len(beats) - 1:
            _warn_invalid(
                index,
                f"divisions 数量({len(divisions)})与区间间隔数({len(beats) - 1})不符",
            )
            continue
        for k, division in enumerate(divisions):
            labels[round(beats[k], 9)] = str(division)
        logger.info(
            "RHYTHM_OVERRIDES 第 %d 条已应用（labels_only，%d 个标签）",
            index + 1,
            len(divisions),
        )
    return labels


__all__ = [
    "normalize_overrides",
    "apply_position_overrides",
    "resolve_label_overrides",
]
