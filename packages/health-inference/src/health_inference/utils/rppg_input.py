"""逐行校验三份原生 CSV，再交叉检查 v2 会话计数、片段与信号结论。"""

import csv
import math
import re
from collections.abc import Iterator, Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path

from health_inference.exceptions import InferenceError
from health_inference.utils.rppg_session import LONG_MAX, integer, read_session, require
from health_inference.utils.rppg_types import RPPGInput, RPPGSession, SegmentRange

PULSE_HEADER = ("segmentIndex", "sampleIndex", "timeMs", "value")
HR_HEADER = ("segmentIndex", "windowStartNs", "windowEndNs", "heartRateBpm", "valid", "reason", "spectralSnrDb")
BEAT_HEADER = ("segmentIndex", "previousPeakTimestampNs", "peakTimestampNs", "intervalNs", "heartRateBpm")
_INTEGER = re.compile(r"[0-9]+\Z", re.ASCII)
_MILLISECONDS = re.compile(r"[0-9]+(?:\.[0-9]{1,6})?\Z", re.ASCII)
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z", re.ASCII)


def _rows(path: Path, header: tuple[str, ...]) -> Iterator[list[str]]:
    """按标准 CSV 引号规则逐记录读取，拒绝错表头和错列数。"""
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        require(next(reader, None) == list(header))
        for row in reader:
            require(len(row) == len(header))
            yield row


def _integer(value: str, minimum: int = 0) -> int:
    """只接受原生编码器的十进制非负 Long 文本。"""
    require(_INTEGER.fullmatch(value) is not None)
    return integer(int(value), minimum)


def _number(value: str, *, positive: bool = False) -> float:
    """解析有限 CSV 数值，不接受空值或布尔文本。"""
    require(_NUMBER.fullmatch(value) is not None)
    parsed = float(value)
    require(math.isfinite(parsed) and (not positive or parsed > 0))
    return parsed


def _pulse_time(value: str, origin: int) -> int:
    """以 Decimal 精确还原六位以内相对毫秒，再用整数相加。"""
    require(_MILLISECONDS.fullmatch(value) is not None)
    relative = Decimal(value) * 1_000_000
    require(relative == relative.to_integral_value() and 0 <= relative <= LONG_MAX)
    return integer(origin + int(relative))


def _read_pulse(path: Path, session: RPPGSession) -> None:
    """流式核对样本、全局顺序和每个声明片段的真实边界。"""
    ranges = session.segment_ranges
    actual_ranges = 0
    count = 0
    current_segment = None
    first_index = last_index = first_time = last_time = segment_count = 0

    def finish_segment() -> None:
        """在片段边界核对真实首末索引、时间及行数。"""
        require(actual_ranges < len(ranges))
        actual = SegmentRange(current_segment, first_index, last_index, first_time, last_time, segment_count)
        require(actual == ranges[actual_ranges])

    for row in _rows(path, PULSE_HEADER):
        segment, index = _integer(row[0]), _integer(row[1])
        timestamp = _pulse_time(row[2], session.sensor_time_origin_ns)
        _number(row[3])
        if current_segment is None or segment != current_segment:
            if current_segment is not None:
                require(segment > current_segment and index > last_index and timestamp > last_time)
                finish_segment()
                actual_ranges += 1
            current_segment = segment
            first_index, first_time, segment_count = index, timestamp, 0
        else:
            require(index > last_index and timestamp > last_time)
        last_index, last_time = index, timestamp
        segment_count += 1
        count += 1
    if current_segment is not None:
        finish_segment()
        actual_ranges += 1
    require(actual_ranges == len(ranges) and count == session.sample_counts["pulseSamples"])


def _segment_range(ranges: Mapping[int, SegmentRange], segment: int, start: int, end: int) -> None:
    """拒绝不存在的片段及片段范围外的时间关联。"""
    require(segment in ranges)
    bounds = ranges[segment]
    require(bounds.first_time_ns <= start <= end <= bounds.last_time_ns)


def _read_hr(path: Path, session: RPPGSession, ranges: Mapping[int, SegmentRange]) -> tuple[int, float | None]:
    """完整校验所有频谱窗口，仅对合法有效窗累积补偿均值。"""
    count = valid_count = 0
    seen: set[tuple[int, int, int]] = set()
    previous: tuple[int, int, int] | None = None
    mean = correction = 0.0
    for row in _rows(path, HR_HEADER):
        segment, start, end = _integer(row[0]), _integer(row[1]), _integer(row[2])
        _segment_range(ranges, segment, start, end)
        identity = (segment, start, end)
        require(identity not in seen)
        if previous is not None:
            require(identity > previous)
            if segment == previous[0]:
                require(end >= previous[2])
        seen.add(identity)
        previous = identity
        require(row[4] in ("true", "false"))
        if row[6] != "":
            _number(row[6])
        count += 1
        if row[4] == "true":
            require(row[5] == "")
            rate = _number(row[3], positive=True)
            valid_count += 1
            # 补偿在线均值避免大数求和溢出，也不先缩小微小正值导致下溢。
            increment = (rate - mean) / valid_count - correction
            updated = mean + increment
            correction = (updated - mean) - increment
            mean = updated
        else:
            require(row[3] == "" and bool(row[5].strip()))
    require(count == session.sample_counts["heartRateWindows"])
    require(valid_count == session.sample_counts["validHeartRateWindows"])
    require(count - valid_count == session.sample_counts["rejectedHeartRateWindows"])
    if valid_count:
        require(math.isfinite(mean) and mean > 0)
    return valid_count, mean if valid_count else None


def _read_beat(path: Path, ranges: Mapping[int, SegmentRange]) -> None:
    """校验逐搏峰顺序和 RR 整数差，不将其心率用于最终汇总。"""
    previous_segment = previous_peak = -1
    for row in _rows(path, BEAT_HEADER):
        segment = _integer(row[0])
        start, peak, interval = _integer(row[1]), _integer(row[2]), _integer(row[3], 1)
        _segment_range(ranges, segment, start, peak)
        require(peak > start and peak - start == interval)
        _number(row[4], positive=True)
        require(segment >= previous_segment)
        if segment == previous_segment:
            require(peak > previous_peak and start >= previous_peak)
        previous_segment, previous_peak = segment, peak


def load_rppg(files: Mapping[str, Path]) -> RPPGInput:
    """完整校验四输入后返回汇总；绝不将技术损坏转成无信号。"""
    try:
        require({"session", "pulse", "hr", "beat"}.issubset(files))
        session = read_session(files["session"])
        _read_pulse(files["pulse"], session)
        ranges = {segment.segment_index: segment for segment in session.segment_ranges}
        valid_count, mean = _read_hr(files["hr"], session, ranges)
        _read_beat(files["beat"], ranges)
        expected_status = "valid_heart_rate" if valid_count else (
            "no_valid_heart_rate" if session.sample_counts["pulseSamples"] or session.sample_counts["heartRateWindows"]
            else "no_waveform"
        )
        require(session.signal_status == expected_status)
        return RPPGInput(session, valid_count, mean)
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, csv.Error,
            InvalidOperation, OverflowError, RecursionError) as error:
        raise InferenceError("INFERENCE.INVALID_INPUT", "推理输入无效") from error
