"""定义手机 RPPG 四文件校验后的会话与汇总结果。"""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SegmentRange:
    """保留一个连续波形片段的精确索引和绝对纳秒范围。"""

    segment_index: int
    first_sample_index: int
    last_sample_index: int
    first_time_ns: int
    last_time_ns: int
    sample_count: int


@dataclass(frozen=True, slots=True)
class RPPGSession:
    """保存已定稿的原生身份及冻结元信息，不推断实际采集时长。"""

    session_id: str
    source: str
    algorithm_version: str
    sensor_time_origin_ns: int
    started_at: str
    finished_at: str
    config: Mapping[str, object]
    camera_summary: Mapping[str, object]
    termination: str
    signal_status: str
    sample_counts: Mapping[str, int]
    segment_ranges: tuple[SegmentRange, ...]


@dataclass(frozen=True, slots=True)
class RPPGInput:
    """只保存流式校验所需的汇总，不复制波形和逐搏记录。"""

    session: RPPGSession
    valid_window_count: int
    heart_rate_mean: float | None
