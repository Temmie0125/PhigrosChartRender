"""谱面与渲染中间数据的模型定义。

数据类集中在本模块，使计算层各模块（chart_parser / easing / timeline）
可以独立引用而不产生循环依赖。
"""

from __future__ import annotations

from dataclasses import dataclass, field


# ==================== 谱面数据类 ====================

@dataclass
class BPMEvent:
    """BPM 变化事件"""

    bpm: float
    start_time: list[int]  # TimeT, 保留原始格式供 time_utils 转换
    # 注: endTime 由下一个 BPMEvent 的 startTime 隐式定义


@dataclass
class MetaData:
    """谱面元信息"""

    rpe_version: int
    background: str
    charter: str
    composer: str
    chart_id: str
    level: str
    name: str
    offset: float
    song: str
    illustration: str = ""  # 可选，曲绘画师
    duration: float = 0.0  # 可选，谱面时长（秒）


@dataclass
class EventData:
    """RPE 事件数据（moveX/moveY/rotate/alpha/speed 统一结构）"""

    bezier: bool  # 是否使用贝塞尔缓动
    bezier_points: list[float]  # [x1, y1, x2, y2] 四个贝塞尔控制点坐标
    easing_left: float  # 缓动左截取边界 [0, 1]
    easing_right: float  # 缓动右截取边界 [0, 1]
    easing_type: int  # 缓动类型编号 1-29
    start: float  # 起始值
    end: float  # 结束值
    start_time: list[int]  # TimeT
    end_time: list[int]  # TimeT
    linkgroup: int  # 链接组（暂不使用）
    start_beat: float = field(init=False)
    end_beat: float = field(init=False)

    def __post_init__(self) -> None:
        # 事件求值会在每个 Note/轨迹采样点重复访问时间边界；解析时缓存
        # 拍数，避免在热路径中反复进行 TimeT 浮点转换。
        from .time_utils import timet_to_beats

        self.start_beat = timet_to_beats(tuple(self.start_time))
        self.end_beat = timet_to_beats(tuple(self.end_time))


@dataclass
class EventLayer:
    """判定线的一个事件层级"""

    move_x_events: list[EventData] = field(default_factory=list)
    move_y_events: list[EventData] = field(default_factory=list)
    rotate_events: list[EventData] = field(default_factory=list)
    alpha_events: list[EventData] = field(default_factory=list)
    speed_events: list[EventData] = field(default_factory=list)
    # 事件热路径索引由 event_evaluator 惰性填充，生命周期与谱面一致，
    # 避免服务进程通过模块级缓存永久持有已经完成的渲染任务。
    event_indices: dict[
        str, tuple[list[EventData], list[EventData], list[float]]
    ] = field(default_factory=dict, init=False, repr=False)


@dataclass
class NoteData:
    """音符数据（已解析为拍数）"""

    type: int  # 1=Tap, 2=Hold, 3=Flick, 4=Drag
    start_time_beat: float  # startTime 转换为拍数
    end_time_beat: float  # endTime 转换为拍数
    position_x: float  # 相对于判定线的 X 落点
    raw_start_time: list[int] = field(default_factory=list)  # 原始 TimeT，用于多押精确比较
    raw_end_time: list[int] = field(default_factory=list)
    # 官谱额外字段（RPE 谱面保持默认值）
    speed: float = 1.0
    floor_position: float = 0.0


@dataclass
class JudgeLineData:
    """判定线数据（已解析）"""

    name: str
    group: int
    texture: str
    father: int  # 父线 ID，-1 表示无父线
    z_order: int
    is_cover: bool
    bpm_factor: float
    notes: list[NoteData]
    event_layers: list[EventLayer]  # 固定 4 个层级
    # RPE 文档规定：未指定时父线角度不继承到子线。
    rotate_with_father: bool = False
    # 官谱每条线有独立 BPM；RPE 谱面此值为 0。
    bpm: float = 0.0


@dataclass
class ChartData:
    """完整的谱面数据（已解析）"""

    bpm_list: list[BPMEvent]
    meta: MetaData
    judge_line_group: list[str]
    judge_line_list: list[JudgeLineData]
    # 解析来源。官谱会自动启用分音拟合。
    is_official: bool = False
    format_version: int = 0


# ==================== 渲染中间数据类 ====================

@dataclass
class NoteRenderInfo:
    """单个音符的渲染信息"""

    note: NoteData  # 原始音符数据引用
    true_x: float  # 游戏画面真实 X 坐标
    beat: float  # startTime 拍数
    end_beat: float  # endTime 拍数（仅 Hold 有效）
    is_multitap: bool  # 是否属于多押
    judge_line_name: str  # 来源判定线名称（调试用）
    column: int  # 所在分栏索引
    x_pixel: float  # 像素 X 坐标
    y_pixel: float  # 像素 Y 坐标（startTime）
    y_pixel_end: float  # 像素 Y 坐标（endTime，仅 Hold 有效）
    judge_line: object | None = None  # 来源判定线引用（供 Hold 轨迹采样）
    line_angle: float = 0.0  # note startTime 时判定线角度（度，4 层 rotateEvents 叠加）
    # 游戏画面真实 Y 落点（判定线 y + positionX·sinθ，startTime 时刻）。
    # 侧边小区域是竖直判定线翻转至水平方向的视图，水平位置按该落点映射，
    # 多条竖直线据此按各自垂直落点自然分列。
    true_y: float = 0.0
    # 判定线本地拍数；beat/end_beat 是映射到统一主谱面时间轴后的拍数。
    local_beat: float | None = None
    local_end_beat: float | None = None
    line_index: int = -1
    chart: object | None = None
    # Note 炸弹防御：False 时保留在统计/标注数据中，但不绘制实际贴图。
    render_enabled: bool = True

    def __post_init__(self) -> None:
        # 保持手工构造 NoteRenderInfo 的旧调用方式兼容。
        if self.local_beat is None:
            self.local_beat = self.beat
        if self.local_end_beat is None:
            self.local_end_beat = self.end_beat


@dataclass
class ColumnInfo:
    """分栏信息"""

    index: int  # 栏索引
    beat_start: float  # 该栏起始拍数
    beat_end: float  # 该栏结束拍数
    pixel_left: float  # 栏左侧像素 X
    pixel_right: float  # 栏右侧像素 X
    pixel_bottom: float  # 栏底部像素 Y
    pixel_top: float  # 栏顶部像素 Y
    pixel_gap_right: float = 0.0  # 该栏右侧额外间距（受影响栏 > 0，其余 0）
    # 实际渲染使用的每栏拍数；默认值保持与 COLUMN_BEATS 兼容。
    column_beats: float = 64.0


@dataclass
class NoteCountStats:
    """Note 统计信息"""

    tap: int = 0
    hold: int = 0
    flick: int = 0
    drag: int = 0

    @property
    def total(self) -> int:
        return self.tap + self.hold + self.flick + self.drag
