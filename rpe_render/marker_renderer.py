"""时值标记、计数标记与位置重合标注。

时值间隔标记绘制在栏内侧右缘，累计计数标记绘制在栏外侧，二者互不重叠；
位置重合的 Note 组在其旁边标注 "×n"（栏内）。
"""

from __future__ import annotations

from math import ceil

from matplotlib.axes import Axes

from .constants import (
    BEAT_HEIGHT_PX,
    COLUMN_BEATS,
    COUNT_MARK_FONT_SIZE,
    COUNT_MARK_INTERVAL,
    MARKER_MARGIN_PX,
    MARKER_TEXT_COLOR,
    MAX_INTERVAL_MARK_BEAT,
    NOTE_OVERLAP_LABEL_OFFSET_PX,
    NOTE_OVERLAP_THRESHOLD_X,
)
from .fonts import get_font
from .models import ColumnInfo, NoteRenderInfo

MARKER_ZORDER = 20

# 标记文字颜色统一取自 constants（默认白色，配合预览区黑色底色）
INTERVAL_TEXT_COLOR = MARKER_TEXT_COLOR
COUNT_TEXT_COLOR = MARKER_TEXT_COLOR

# 时值间隔标记向栏内收缩的距离（px）
INTERVAL_INSET_PX = 0.0

# 附点/双附点时值判定容差（拍）。官谱与拟合输出中的附点时值均为精确值
# （如附点 16 分 = 0.375 拍 = 6/16，双附点 16 分 = 0.4375 拍 = 7/16），
# 超出容差的近似间隔按就近整数分音兜底。
DOTTED_LABEL_TOLERANCE_BEATS = 1e-6


def interval_label(interval: float) -> str:
    """间隔（拍）→ 时值标签。

    三级判定：
    1. 精确附点：interval = 6/2^k（基础时值 4/2^k 的 1.5 倍，如 0.375 拍
       = 附点 16 分）→ "N."（如 "16."、"32."）
    2. 精确双附点：interval = 7/2^k（基础时值的 1.75 倍，如 0.4375 拍
       = 双附点 16 分，官谱 14T 书写）→ "N.."（如 "16.."、"32.."）
    3. 其余按就近 N 分音取整：label = round(4 / interval)（如 1/4 拍 →
       "16"，1/3 拍 → "12"，0.2 拍（多 BPM 线精确写出的 20 分）→ "20"）
    """
    for exponent in (3, 4, 5, 6):
        base = 2**exponent
        if abs(interval - 6.0 / base) <= DOTTED_LABEL_TOLERANCE_BEATS:
            return f"{base}."
    for exponent in (3, 4, 5, 6):
        base = 2**exponent
        if abs(interval - 7.0 / base) <= DOTTED_LABEL_TOLERANCE_BEATS:
            return f"{base}.."
    return str(round(4.0 / interval))


def compute_interval_markers(
    notes: list[NoteRenderInfo],
    column_beats: float = COLUMN_BEATS,
    label_overrides: dict[float, str] | None = None,
) -> list[tuple[float, float, str]]:
    """计算时值间隔标记。

    规则（D10）：
    - 筛选 type IN (Tap=1, Hold=2) 的 Note，跨类型混合后按主谱面 beat 排序
    - 仅标记 0 < 间隔 <= MAX_INTERVAL_MARK_BEAT（默认 0.49，即小于 1/2 拍）
      的位置；间隔 1/2 拍（八分音符）及以上不标记
    - 标记文字为 N 分音符刻度：精确附点为 "N."，其余 label = round(4 / interval)，
      如间隔 1/4 拍（16 分）→ "16"，1/8 拍（32 分）→ "32"，0.375 拍
      （附点 16 分）→ "16."，0.4375 拍（双附点 16 分）→ "16.."
    - ``label_overrides``（RHYTHM_OVERRIDES labels_only 模式，键 = 间隔起点
      拍）优先于自动判定，仅改文字不动 Note 位置
    - 标记位置取两个 Note 之间的间隔中点（而非第二个 Note 的位置），
      使标记落在间隔中央；栏索引按中点所属栏计算

    Returns:
        [(beat, column_index, label), ...]
    """
    filtered = [n for n in notes if n.note.type in (1, 2)]
    filtered.sort(key=lambda n: (n.beat, n.column))

    markers: list[tuple[float, float, str]] = []
    for i in range(1, len(filtered)):
        prev = filtered[i - 1]
        curr = filtered[i]
        interval = curr.beat - prev.beat  # 拍数差

        if 0 < interval <= MAX_INTERVAL_MARK_BEAT:
            label = None
            if label_overrides:
                label = label_overrides.get(round(prev.beat, 9))
            if label is None:
                label = interval_label(interval)
            mid_beat = (prev.beat + curr.beat) / 2.0  # 间隔中点
            markers.append(
                (mid_beat, float(int(mid_beat // column_beats)), label)
            )

    return markers


def compute_count_markers(
    notes: list[NoteRenderInfo],
    max_beat: float,
    column_beats: float = COLUMN_BEATS,
) -> list[tuple[float, float, int]]:
    """计算每 4 拍的 Note 累计计数标记（含每栏顶边）。

    对每 4 拍的节点，统计从谱面开始到该时刻（含）的所有 Note 总数。
    节点按栏生成：每栏自底边逐节点标记到顶边（含），栏号直接取该栏索引。
    栏顶边与下一栏底边是同一拍，因此该拍会在两栏各标一次——与左侧拍号
    标记在栏边界处的表现一致，保证每栏右缘的计数刻度完整（旧实现把栏顶
    节点判给下一栏，导致它被画到下一栏底部、末栏更被直接丢弃）。

    每栏拍数在配置与智能分栏下均为 4 的倍数，故栏顶边必然落在节点上。

    Returns:
        [(beat, column_index, count), ...]，按栏升序、栏内拍数升序
    """
    sorted_notes = sorted(notes, key=lambda n: n.beat)

    column_beats = max(float(column_beats), 1e-6)
    # 栏数与 compute_columns 保持一致：末栏顶边即时间轴末端
    num_columns = 1 if max_beat <= 0 else int(ceil(max_beat / column_beats))

    markers: list[tuple[float, float, int]] = []
    note_idx = 0
    cumulative = 0

    for col in range(num_columns):
        col_start = col * column_beats
        for offset in range(0, int(column_beats) + 1, COUNT_MARK_INTERVAL):
            check_beat = col_start + offset
            while (
                note_idx < len(sorted_notes)
                and sorted_notes[note_idx].beat <= check_beat
            ):
                cumulative += 1
                note_idx += 1
            markers.append((float(check_beat), float(col), cumulative))

    return markers


def compute_overlap_groups(
    notes: list[NoteRenderInfo],
    threshold_x: float = NOTE_OVERLAP_THRESHOLD_X,
) -> list[list[NoteRenderInfo]]:
    """按映射到主谱面的实际开始时间聚类重合的 Note 组。

    规则（仅考虑开始时间处的重叠）：
    - 同一实际开始时间（映射后的 beat 相同）的 Note 才可能重合；不同开始时间的
      Note 即使渲染位置接近也不成组
    - Hold 仅以头部（startTime）参与判定，持续期间覆盖的其他 Note 不计入
    - 组内进一步按谱面原始 X 距离聚类：与组内任一成员的 |true_x| 距离
      <= 阈值即视为重合

    Args:
        notes: 全部 Note 的渲染信息（需含 beat 与 true_x）
        threshold_x: 重合判定阈值（谱面原始 X 距离，游戏坐标单位，默认 75.0）

    Returns:
        重合组列表，每组 >= 2 个 Note；无重合时返回空列表
    """
    by_start: dict[float, list[NoteRenderInfo]] = {}
    for n in notes:
        by_start.setdefault(n.beat, []).append(n)

    groups: list[list[NoteRenderInfo]] = []
    for members in by_start.values():
        if len(members) < 2:
            continue
        # 同刻成员按原始 X 排序后贪心聚类（与组内任一成员距离 <= 阈值即入组）
        subs: list[list[NoteRenderInfo]] = []
        for member in sorted(members, key=lambda n: n.true_x):
            for sub in subs:
                if any(abs(member.true_x - m.true_x) <= threshold_x for m in sub):
                    sub.append(member)
                    break
            else:
                subs.append([member])
        groups.extend(sub for sub in subs if len(sub) >= 2)

    return groups


def _beat_to_y(
    beat: float, col_index: int, column_beats: float = COLUMN_BEATS
) -> float:
    """栏内 Y 像素（下落式，从底部向上递增）。"""
    return (beat - col_index * column_beats) * BEAT_HEIGHT_PX


def _edge_va(y: float, col: ColumnInfo) -> str:
    """标记文字的垂直对齐：避开画布上下边缘（信息栏交界处）裁剪。"""
    if y <= 0:
        return "bottom"
    if y >= col.pixel_top:
        return "top"
    return "center"


def render_markers(
    ax: Axes,
    columns: list[ColumnInfo],
    notes: list[NoteRenderInfo],
    label_overrides: dict[float, str] | None = None,
) -> None:
    """在 Axes 上绘制所有标记（时值间隔 + 累计计数）。

    - 时值间隔标记：栏内侧右缘（向内靠），颜色 #666666，字号 7；
      ``label_overrides``（RHYTHM_OVERRIDES labels_only）优先于自动判定
    - 累计计数标记：栏外侧，颜色 #333333，字号 7
    """
    if not columns:
        return

    # ---- 时值间隔标记（栏内右缘，与外侧计数错开）----
    column_beats = columns[0].column_beats
    for beat, col_index, label in compute_interval_markers(
        notes, column_beats, label_overrides
    ):
        if col_index < 0 or col_index >= len(columns):
            continue
        col = columns[int(col_index)]
        y = _beat_to_y(beat, int(col_index), column_beats)
        ax.text(
            col.pixel_right - INTERVAL_INSET_PX,
            y,
            label,
            ha="right",
            va=_edge_va(y, col),
            fontproperties=get_font(COUNT_MARK_FONT_SIZE),
            color=INTERVAL_TEXT_COLOR,
            zorder=MARKER_ZORDER,
        )

    # ---- 累计计数标记（栏外右侧）----
    max_beat = columns[-1].beat_end
    for beat, col_index, count in compute_count_markers(
        notes, max_beat, column_beats
    ):
        if col_index < 0 or col_index >= len(columns):
            continue
        col = columns[int(col_index)]
        y = _beat_to_y(beat, int(col_index), column_beats)
        ax.text(
            col.pixel_right + MARKER_MARGIN_PX,
            y,
            str(count),
            ha="left",
            va=_edge_va(y, col),
            fontproperties=get_font(COUNT_MARK_FONT_SIZE),
            color=COUNT_TEXT_COLOR,
            zorder=MARKER_ZORDER,
        )


def render_overlap_markers(
    ax: Axes,
    notes: list[NoteRenderInfo],
    threshold_x: float = NOTE_OVERLAP_THRESHOLD_X,
) -> None:
    """在开始时间重合的 Note 组旁边标注 "×n"。

    标注写在组最右 Note 的右侧（栏内，紧挨 Note 图标），
    垂直位置为组内 Note 的开始时间（组内同刻，y 相同）。
    """
    for group in compute_overlap_groups(notes, threshold_x):
        x = max(n.x_pixel for n in group) + NOTE_OVERLAP_LABEL_OFFSET_PX
        y = group[0].y_pixel
        ax.text(
            x,
            y,
            f"×{len(group)}",
            ha="left",
            va="center",
            fontproperties=get_font(8.0),
            color=MARKER_TEXT_COLOR,
            zorder=MARKER_ZORDER,
        )
