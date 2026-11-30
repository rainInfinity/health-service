"""严格读取原生 v2 JSON 的真实字段和数值类型，保留整数纳秒。"""

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from health_inference.utils.rppg_types import RPPGSession, SegmentRange

LONG_MAX = 2**63 - 1
NORMAL_TERMINATIONS = frozenset({"target_duration", "observation_timeout"})
TERMINATIONS = NORMAL_TERMINATIONS | {"user_stop", "page_left", "app_background", "interrupted"}
SIGNAL_STATUSES = frozenset({"valid_heart_rate", "no_valid_heart_rate", "no_waveform"})
_DECIMAL_INTEGER = re.compile(r"[0-9]+\Z", re.ASCII)
_UTC_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|\+00:00)\Z", re.ASCII)


def require(condition: bool) -> None:
    """使结构损坏只携带固定内部异常，不携带输入正文。"""
    if not condition:
        raise ValueError("RPPG 输入无效")


def obj(value: object, keys: str) -> dict:
    """只接受原生对象及其完整固定字段集合。"""
    require(type(value) is dict and set(value) == set(keys.split()))
    return value


def text(value: object) -> str:
    """拒绝空白身份及错误类型。"""
    require(type(value) is str and bool(value.strip()))
    return value


def integer(value: object, minimum: int = 0, maximum: int = LONG_MAX) -> int:
    """JSON 整数字段不接受浮点、字符串或布尔替代。"""
    require(type(value) is int and minimum <= value <= maximum)
    return value


def nanos(value: object) -> int:
    """绝对纳秒只能由十进制字符串解释为原生 Long。"""
    require(type(value) is str and _DECIMAL_INTEGER.fullmatch(value) is not None)
    return integer(int(value))


def number(value: object, minimum: float = -math.inf, *, positive: bool = False) -> float:
    """仅接受有限 JSON 数值，明确排除布尔。"""
    require(type(value) in (int, float))
    parsed = float(value)
    require(math.isfinite(parsed) and parsed >= minimum and (not positive or parsed > 0))
    return parsed


def boolean(value: object) -> None:
    """布尔字段不得接受 0/1。"""
    require(type(value) is bool)


def choice(value: object, choices: set[str] | frozenset[str]) -> str:
    """对原生枚举执行严格字符串校验。"""
    require(type(value) is str and value in choices)
    return value


def _timestamp(value: object) -> tuple[datetime, int]:
    """严格解析 UTC 起止时间，不使用墙钟参与信号计算。"""
    require(type(value) is str and _UTC_TIME.fullmatch(value) is not None)
    parsed = datetime.fromisoformat(value)
    require(parsed.utcoffset() == timedelta(0))
    fraction = value[20:].split("Z", 1)[0].split("+", 1)[0] if value[19:20] == "." else ""
    return parsed.replace(microsecond=0), int(fraction.ljust(9, "0") or "0")


def _config(value: object) -> dict:
    """校验冻结配置的原生字段、类型及自身关系，不重新评价窗口。"""
    config = obj(value, """configVersion reviewStatus colorAssumptionId cameraRequest
        observationTimeoutNanos targetMeasurementDurationNanos faceReadiness resamplingRateHz
        maximumInterpolationGapNanos posWindowNanos filterStartupExclusionNanos bandpassLowHz
        bandpassHighHz minimumHeartRateBpm maximumHeartRateBpm heartRateWindowNanos
        heartRateStepNanos minimumHeartRateSnrDb heartRateQuality beatDetection
        realtimeBatchNanos realtimeBufferNanos""")
    text(config["configVersion"])
    choice(config["reviewStatus"], {"pending-review"})
    choice(config["colorAssumptionId"], {"BT601_LIMITED_V1"})
    camera = obj(config["cameraRequest"], """lensFacing preferredWidthPx preferredHeightPx
        preferredFps exposureAuto whiteBalanceAuto focusAuto exposureLocked whiteBalanceLocked torchEnabled""")
    choice(camera["lensFacing"], {"front"})
    for key in ("preferredWidthPx", "preferredHeightPx"):
        integer(camera[key], 1, 2**31 - 1)
    number(camera["preferredFps"], positive=True)
    for key in ("exposureAuto", "whiteBalanceAuto", "focusAuto", "exposureLocked",
                "whiteBalanceLocked", "torchEnabled"):
        boolean(camera[key])
    for key in ("observationTimeoutNanos", "targetMeasurementDurationNanos",
                "maximumInterpolationGapNanos", "posWindowNanos", "heartRateWindowNanos",
                "heartRateStepNanos", "realtimeBatchNanos", "realtimeBufferNanos"):
        integer(config[key], 1)
    integer(config["filterStartupExclusionNanos"])
    require(config["heartRateStepNanos"] <= config["heartRateWindowNanos"])
    require(config["realtimeBatchNanos"] <= config["realtimeBufferNanos"])
    rate = number(config["resamplingRateHz"], positive=True)
    low = number(config["bandpassLowHz"], positive=True)
    high = number(config["bandpassHighHz"], positive=True)
    require(low < high < rate / 2)
    minimum_hr = number(config["minimumHeartRateBpm"], positive=True)
    maximum_hr = number(config["maximumHeartRateBpm"], positive=True)
    require(minimum_hr < maximum_hr and minimum_hr / 60 >= low and maximum_hr / 60 <= high)
    number(config["minimumHeartRateSnrDb"])
    face = obj(config["faceReadiness"], """minimumFaceWidthFraction maximumYawDegrees
        maximumPitchDegrees maximumRollDegrees minimumRoiCoverageFraction requiredContinuousNanos
        maximumAdjacentValidGapNanos maximumCenterShiftFaceWidths minimumFaceScaleRatio
        maximumFaceScaleRatio maximumAspectRatioChangeFraction""")
    for key in ("minimumFaceWidthFraction", "minimumRoiCoverageFraction"):
        require(number(face[key], 0) <= 1)
    for key in ("maximumYawDegrees", "maximumPitchDegrees", "maximumRollDegrees",
                "maximumCenterShiftFaceWidths", "maximumAspectRatioChangeFraction"):
        number(face[key], 0)
    integer(face["requiredContinuousNanos"])
    integer(face["maximumAdjacentValidGapNanos"], 1)
    require(number(face["maximumFaceScaleRatio"], positive=True)
            >= number(face["minimumFaceScaleRatio"], positive=True))
    quality = obj(config["heartRateQuality"], """version windowFunction snrPowerBand
        snrMainLobeHalfWidthBins snrMainLobeHalfWidthHz""")
    text(quality["version"])
    choice(quality["windowFunction"], {"symmetric-hann"})
    choice(quality["snrPowerBand"], {"search-range-bin-centers"})
    number(quality["snrMainLobeHalfWidthBins"], positive=True)
    number(quality["snrMainLobeHalfWidthHz"], positive=True)
    beat = obj(config["beatDetection"], """version prominenceWindowNanos minimumProminence
        prominenceRangeFraction refractoryNanos maximumIntervalChangeFraction resultTimeoutNanos
        maximumSamplePeriodDeviationFraction minimumHeartRateBpm maximumHeartRateBpm""")
    text(beat["version"])
    for key in ("prominenceWindowNanos", "refractoryNanos", "resultTimeoutNanos"):
        integer(beat[key], 1)
    require(beat["resultTimeoutNanos"] > beat["refractoryNanos"])
    number(beat["minimumProminence"], positive=True)
    require(number(beat["prominenceRangeFraction"], positive=True) <= 1)
    require(number(beat["maximumIntervalChangeFraction"], positive=True) < 1)
    require(number(beat["maximumSamplePeriodDeviationFraction"], 0) < 1)
    require(number(beat["minimumHeartRateBpm"], positive=True) == minimum_hr)
    require(number(beat["maximumHeartRateBpm"], positive=True) == maximum_hr)
    return config


def _camera_config(value: object) -> None:
    """校验设备请求与提交配置，包括原生可空的手动参数。"""
    camera = obj(value, "cameraId targetResolution targetFps torchEnabled exposure whiteBalance focus")
    text(camera["cameraId"])
    resolution = obj(camera["targetResolution"], "width height")
    for dimension in resolution.values():
        parsed = number(dimension, positive=True)
        require(parsed.is_integer() and parsed <= 2**31 - 1)
    number(camera["targetFps"], positive=True)
    boolean(camera["torchEnabled"])
    exposure = obj(camera["exposure"], "mode compensationIndex timeNanos iso locked")
    choice(exposure["mode"], {"auto", "manual"})
    boolean(exposure["locked"])
    for key in ("compensationIndex", "timeNanos", "iso"):
        if exposure[key] is not None:
            number(exposure[key])
    balance = obj(camera["whiteBalance"], "mode locked")
    choice(balance["mode"], {"auto", "off", "incandescent", "fluorescent", "warm-fluorescent",
                             "daylight", "cloudy-daylight", "twilight", "shade"})
    boolean(balance["locked"])
    focus = obj(camera["focus"], "mode distanceDiopters")
    choice(focus["mode"], {"auto", "off", "manual"})
    if focus["distanceDiopters"] is not None:
        number(focus["distanceDiopters"], 0)


def _camera_summary(value: object) -> dict:
    """区分请求配置、实际帧几何和可空观测结果。"""
    summary = obj(value, "cameraId requestedConfig submittedConfig adjustments actualFrame observedFps")
    text(summary["cameraId"])
    for key in ("requestedConfig", "submittedConfig"):
        _camera_config(summary[key])
    require(type(summary["adjustments"]) is list)
    for adjustment_value in summary["adjustments"]:
        adjustment = obj(adjustment_value, "field requestedValue submittedValue reason")
        for field in adjustment.values():
            require(type(field) is str)
    if summary["observedFps"] is not None:
        number(summary["observedFps"], positive=True)
    if summary["actualFrame"] is not None:
        frame = obj(summary["actualFrame"], "width height crop sensorOrientationDegrees mirrored")
        for key in ("width", "height"):
            integer(frame[key], 1, 2**31 - 1)
        crop = obj(frame["crop"], "left top width height")
        for key in ("left", "top"):
            integer(crop[key], 0, 2**31 - 1)
        for key in ("width", "height"):
            integer(crop[key], 1, 2**31 - 1)
        require(crop["left"] + crop["width"] <= frame["width"])
        require(crop["top"] + crop["height"] <= frame["height"])
        if frame["sensorOrientationDegrees"] is not None:
            integer(frame["sensorOrientationDegrees"], 0, 359)
        boolean(frame["mirrored"])
    return summary


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    """拒绝重复 JSON 属性，防止不同读取器解释出不同真值。"""
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def _freeze(value: object) -> object:
    """递归冻结原生元信息，禁止执行器改写配置或相机事实。"""
    if type(value) is dict:
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if type(value) is list:
        return tuple(_freeze(item) for item in value)
    return value


def read_session(path: Path) -> RPPGSession:
    """按原生字段解析元信息；文件异常由四文件统一入口安全转换。"""
    with path.open("r", encoding="utf-8") as stream:
        root = json.load(stream, object_pairs_hook=_unique_object)
    root = obj(root, """schemaVersion algorithmVersion sessionId source sensorTimeOriginNs
        startedAt finishedAt config cameraSummary termination signalStatus sampleCounts segmentRanges complete""")
    require(root["schemaVersion"] == "rppg-session-v2")
    require(root["complete"] is True)
    require(_timestamp(root["finishedAt"]) >= _timestamp(root["startedAt"]))
    config = _config(root["config"])
    camera = _camera_summary(root["cameraSummary"])
    counts = obj(root["sampleCounts"],
                 "pulseSamples heartRateWindows validHeartRateWindows rejectedHeartRateWindows")
    for count in counts.values():
        integer(count)
    require(counts["heartRateWindows"] == counts["validHeartRateWindows"] + counts["rejectedHeartRateWindows"])
    require(type(root["segmentRanges"]) is list)
    ranges = []
    for value in root["segmentRanges"]:
        value = obj(value, "segmentIndex firstSampleIndex lastSampleIndex firstTimeNs lastTimeNs sampleCount")
        segment = SegmentRange(
            integer(value["segmentIndex"]), integer(value["firstSampleIndex"]),
            integer(value["lastSampleIndex"]), nanos(value["firstTimeNs"]),
            nanos(value["lastTimeNs"]), integer(value["sampleCount"], 1),
        )
        require(segment.last_sample_index >= segment.first_sample_index)
        require(segment.last_time_ns >= segment.first_time_ns)
        if ranges:
            previous = ranges[-1]
            require(segment.segment_index > previous.segment_index)
            require(segment.first_sample_index > previous.last_sample_index)
            require(segment.first_time_ns > previous.last_time_ns)
        ranges.append(segment)
    return RPPGSession(
        session_id=text(root["sessionId"]), source=choice(root["source"], {"active", "passive"}),
        algorithm_version=text(root["algorithmVersion"]), sensor_time_origin_ns=nanos(root["sensorTimeOriginNs"]),
        started_at=root["startedAt"], finished_at=root["finishedAt"], config=_freeze(config),
        camera_summary=_freeze(camera), termination=choice(root["termination"], TERMINATIONS),
        signal_status=choice(root["signalStatus"], SIGNAL_STATUSES),
        sample_counts=MappingProxyType(counts), segment_ranges=tuple(ranges),
    )
