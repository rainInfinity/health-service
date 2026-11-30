"""验证原生四文件、精确时间及技术损坏优先级。"""

import csv
import io
import json
from decimal import Decimal

import pytest
from health_inference.exceptions import InferenceError
from health_inference.utils.rppg_input import load_rppg

from tests.rppg_inputs import SENSOR_ORIGIN_NS, rppg_input_bytes


def _invalid(inference_input):
    """断言技术损坏统一公开受控输入错误。"""
    with pytest.raises(InferenceError) as error:
        load_rppg(inference_input.files)
    assert error.value.code == "INFERENCE.INVALID_INPUT"
    assert error.value.safe_message == "推理输入无效"


def test_native_v2_four_files_keep_nanosecond_identity_and_quoted_reason(input_factory):
    """真实样例同时覆盖大纳秒、1ns 相对时间及标准 CSV 转义。"""
    request = input_factory()
    loaded = load_rppg(request.files)
    assert loaded.valid_window_count == 3
    assert loaded.heart_rate_mean == 80.0
    assert loaded.session.sensor_time_origin_ns == SENSOR_ORIGIN_NS > 2**53
    assert loaded.session.segment_ranges[0].first_time_ns == SENSOR_ORIGIN_NS + 1
    assert loaded.session.config["configVersion"] == "rppg-experiment-v2-3s"
    assert len(request.files["beat"].read_text().splitlines()) == 1
    reasons = list(csv.DictReader(io.StringIO(request.files["hr"].read_text(), newline="")))
    assert reasons[-1]["reason"] == '工程拒绝,含"引号"\n及换行'
    with pytest.raises(TypeError):
        loaded.session.config["configVersion"] = "不能改写"


@pytest.mark.parametrize("empty_signal,expected", [(False, "no_valid_heart_rate"), (True, "no_waveform")])
def test_legal_empty_beat_and_signal_are_structurally_valid(input_factory, empty_signal, expected):
    """仅表头文件由内容一致性决定合法性，不强制存在逐搏。"""
    loaded = load_rppg(input_factory(heart_rates=(), empty_signal=empty_signal).files)
    assert loaded.heart_rate_mean is None
    assert loaded.valid_window_count == 0
    assert loaded.session.signal_status == expected


@pytest.mark.parametrize("missing", ["session", "pulse", "hr", "beat"])
def test_missing_logical_file_is_controlled(input_factory, missing):
    """四个逻辑输入均不可由后端补造。"""
    blobs = rppg_input_bytes()
    del blobs[missing]
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("logical", ["session", "pulse", "hr", "beat"])
def test_unreadable_or_invalid_utf8_file_is_controlled(input_factory, logical):
    """文件不存在及 UTF-8 损坏不能泄漏为未受控异常。"""
    request = input_factory()
    request.files[logical].unlink()
    _invalid(request)
    request.files[logical].write_bytes(b"\xff\xfe")
    _invalid(request)


@pytest.mark.parametrize("path,value", [
    (("schemaVersion",), "rppg-session-v1"), (("schemaVersion",), None),
    (("complete",), False), (("complete",), 1), (("complete",), "true"),
    (("sessionId",), "  "), (("sessionId",), 9), (("algorithmVersion",), ""),
    (("source",), "unknown"), (("source",), []),
    (("sensorTimeOriginNs",), SENSOR_ORIGIN_NS), (("sensorTimeOriginNs",), "1.5"),
    (("sensorTimeOriginNs",), "-1"), (("sensorTimeOriginNs",), str(2**63)),
    (("startedAt",), "2026-11-27"), (("startedAt",), "2026-11-27T01:00:00+01:00"),
    (("finishedAt",), "2026-11-26T00:00:00Z"), (("finishedAt",), True),
    (("termination",), "unknown"), (("signalStatus",), "no_waveform"),
    (("sampleCounts", "pulseSamples"), True), (("sampleCounts", "pulseSamples"), "121"),
    (("sampleCounts", "pulseSamples"), 121.0), (("sampleCounts", "pulseSamples"), -1),
    (("sampleCounts", "pulseSamples"), 2**63), (("sampleCounts", "pulseSamples"), 120),
    (("sampleCounts", "heartRateWindows"), 5), (("sampleCounts", "validHeartRateWindows"), 4),
    (("sampleCounts", "rejectedHeartRateWindows"), 0),
    (("segmentRanges",), []), (("segmentRanges",), {}),
    (("segmentRanges", 0, "segmentIndex"), True),
    (("segmentRanges", 0, "firstSampleIndex"), 1),
    (("segmentRanges", 0, "lastSampleIndex"), 0),
    (("segmentRanges", 0, "firstTimeNs"), str(SENSOR_ORIGIN_NS)),
    (("segmentRanges", 0, "lastTimeNs"), str(SENSOR_ORIGIN_NS + 6_000_000_000)),
    (("segmentRanges", 0, "sampleCount"), 0),
    (("segmentRanges", 0, "sampleCount"), 122),
])
def test_session_structure_counts_and_ranges_are_strict(input_factory, session_mutation, path, value):
    """结构、类型、四项计数及声明片段必须与原始记录一致。"""
    _invalid(input_factory(session_mutation(rppg_input_bytes(), path, value)))


@pytest.mark.parametrize("content", [b"[]", b"{", b"null", b'{"complete":true,"complete":false}'])
def test_nonobject_corrupt_or_duplicate_json_is_invalid(input_factory, content):
    """拒绝非对象、未完成 JSON 及重复属性。"""
    blobs = rppg_input_bytes()
    blobs["session"] = content
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("path,value", [
    (("config",), {}), (("config", "configVersion"), ""),
    (("config", "reviewStatus"), "approved"), (("config", "colorAssumptionId"), "unknown"),
    (("config", "cameraRequest", "preferredWidthPx"), 640.0),
    (("config", "cameraRequest", "preferredHeightPx"), True),
    (("config", "cameraRequest", "preferredFps"), "30"),
    (("config", "cameraRequest", "exposureAuto"), 1),
    (("config", "cameraRequest", "lensFacing"), "back"),
    (("config", "observationTimeoutNanos"), 1.0),
    (("config", "targetMeasurementDurationNanos"), 0),
    (("config", "maximumInterpolationGapNanos"), True),
    (("config", "filterStartupExclusionNanos"), -1),
    (("config", "heartRateStepNanos"), 4_000_000_000),
    (("config", "realtimeBufferNanos"), 1),
    (("config", "resamplingRateHz"), float("inf")),
    (("config", "bandpassHighHz"), 12),
    (("config", "minimumHeartRateBpm"), 0),
    (("config", "minimumHeartRateSnrDb"), float("nan")),
    (("config", "faceReadiness", "minimumFaceWidthFraction"), 1.1),
    (("config", "faceReadiness", "maximumYawDegrees"), -1),
    (("config", "faceReadiness", "requiredContinuousNanos"), "1000"),
    (("config", "faceReadiness", "minimumFaceScaleRatio"), 2),
    (("config", "heartRateQuality", "version"), ""),
    (("config", "heartRateQuality", "snrMainLobeHalfWidthBins"), True),
    (("config", "beatDetection", "prominenceWindowNanos"), "1000"),
    (("config", "beatDetection", "prominenceRangeFraction"), 2),
    (("config", "beatDetection", "maximumIntervalChangeFraction"), 1),
    (("config", "beatDetection", "resultTimeoutNanos"), 1),
    (("config", "beatDetection", "minimumHeartRateBpm"), 50),
    (("cameraSummary",), {}), (("cameraSummary", "cameraId"), 1),
    (("cameraSummary", "observedFps"), False),
    (("cameraSummary", "adjustments"), {}),
    (("cameraSummary", "adjustments"), [{"field": "fps", "requestedValue": 30,
                                          "submittedValue": "20", "reason": "device"}]),
    (("cameraSummary", "requestedConfig", "targetResolution", "width"), "640"),
    (("cameraSummary", "submittedConfig", "targetResolution", "height"), 480.1),
    (("cameraSummary", "submittedConfig", "targetFps"), True),
    (("cameraSummary", "submittedConfig", "torchEnabled"), 0),
    (("cameraSummary", "submittedConfig", "exposure", "mode"), "unknown"),
    (("cameraSummary", "submittedConfig", "exposure", "iso"), "100"),
    (("cameraSummary", "submittedConfig", "whiteBalance", "locked"), "false"),
    (("cameraSummary", "submittedConfig", "focus", "distanceDiopters"), float("nan")),
    (("cameraSummary", "actualFrame", "width"), 640.0),
    (("cameraSummary", "actualFrame", "crop", "width"), 641),
    (("cameraSummary", "actualFrame", "sensorOrientationDegrees"), True),
    (("cameraSummary", "actualFrame", "mirrored"), "false"),
])
def test_config_and_camera_actual_types_are_checked(input_factory, session_mutation, path, value):
    """冻结配置及相机摘要完整校验，不接受 Python 宽松数值替代。"""
    _invalid(input_factory(session_mutation(rppg_input_bytes(), path, value)))


@pytest.mark.parametrize("name", ["pulse", "hr", "beat"])
@pytest.mark.parametrize("kind", ["wrong_header", "empty", "short_row", "broken_quote"])
def test_csv_structure_is_not_repaired(input_factory, name, kind):
    """错表头、错列、空文件及损坏引号均不自动修复。"""
    blobs = rppg_input_bytes()
    header = blobs[name].split(b"\n", 1)[0]
    blobs[name] = {
        "wrong_header": b"wrong,header\n",
        "empty": b"",
        "short_row": header + b"\n0,0\n",
        "broken_quote": header + b'\n"unterminated\n',
    }[kind]
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("column,value", [
    (0, "-1"), (0, "true"), (0, "1.0"), (0, str(2**63)),
    (1, "-1"), (1, "0.1"), (1, "true"),
    (2, "0.0000001"), (2, "-1"), (2, "NaN"), (2, "Infinity"),
    (2, "1e-6"), (2, "9223372036854775808"),
    (3, "NaN"), (3, "Infinity"), (3, "true"), (3, ""),
])
def test_pulse_values_are_strict(input_factory, csv_mutation, column, value):
    """整数、六位相对毫秒及有限幅值执行各自类型合同。"""
    blobs = csv_mutation(rppg_input_bytes(), "pulse", lambda rows: rows[1].__setitem__(column, value))
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("kind", ["same_index", "reverse_time", "segment_return", "duplicate_sample"])
def test_pulse_order_is_never_sorted_or_deduplicated(input_factory, csv_mutation, kind):
    """原始样本顺序和身份不能经排序或去重改写。"""
    def change(rows):
        """分别制造样本身份、时间或片段顺序冲突。"""
        if kind == "same_index":
            rows[2][1] = rows[1][1]
        elif kind == "reverse_time":
            rows[2][2] = rows[1][2]
        elif kind == "segment_return":
            rows[2][0] = "1"
        else:
            rows.insert(2, rows[1])
    _invalid(input_factory(csv_mutation(rppg_input_bytes(), "pulse", change)))


@pytest.mark.parametrize("column,value", [
    (0, "9"), (0, "true"), (1, "1.5"), (1, "-1"), (2, str(2**63)),
    (3, ""), (3, "0"), (3, "-1"), (3, "NaN"), (3, "Infinity"), (3, "true"),
    (4, "True"), (4, "1"), (4, "false"), (4, " true"),
    (5, "有效窗不应有原因"), (6, "NaN"), (6, "Infinity"), (6, "true"),
])
def test_hr_validity_and_numeric_fields_are_strict(input_factory, csv_mutation, column, value):
    """有效频谱窗必须提供有限正心率及原生布尔文本。"""
    blobs = csv_mutation(rppg_input_bytes(), "hr", lambda rows: rows[1].__setitem__(column, value))
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("column,value", [(3, "75"), (4, "true"), (5, ""), (5, "  ")])
def test_rejected_hr_cannot_have_a_value_or_missing_reason(input_factory, csv_mutation, column, value):
    """拒绝窗只能保存空心率和非空白原因。"""
    blobs = csv_mutation(rppg_input_bytes(), "hr", lambda rows: rows[-1].__setitem__(column, value))
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("kind", ["duplicate", "reverse", "end_before_start", "outside_range", "end_reverses"])
def test_hr_identity_time_order_and_segment_association(input_factory, csv_mutation, kind):
    """窗口身份唯一、有序且完全落在真实片段范围内。"""
    def change(rows):
        """保留其余字段，仅改变待测窗口身份或时间关系。"""
        if kind == "duplicate":
            rows[2] = list(rows[1])
        elif kind == "reverse":
            rows[1], rows[2] = rows[2], rows[1]
        elif kind == "end_before_start":
            rows[1][2] = str(int(rows[1][1]) - 1)
        elif kind == "outside_range":
            rows[1][1] = str(SENSOR_ORIGIN_NS)
        else:
            rows[2][2] = str(int(rows[1][2]) - 1)
    _invalid(input_factory(csv_mutation(rppg_input_bytes(), "hr", change)))


def test_distinct_windows_one_nanosecond_apart_are_not_collapsed(input_factory, csv_mutation):
    """浮点精确整数范围外的相邻纳秒仍代表不同窗口。"""
    def change(rows):
        """制造两条绝对时间只差一纳秒的不同窗口。"""
        rows[2][1] = str(int(rows[1][1]) + 1)
        rows[2][2] = str(int(rows[1][2]) + 1)
    loaded = load_rppg(input_factory(csv_mutation(rppg_input_bytes(), "hr", change)).files)
    assert loaded.valid_window_count == 3
    assert loaded.heart_rate_mean == 80.0


def _with_beats(blobs, csv_mutation):
    """加入两条纳秒精确且与最终频谱均值不同的合法逐搏。"""
    start = SENSOR_ORIGIN_NS + 1
    return csv_mutation(blobs, "beat", lambda rows: rows.extend([
        ["0", str(start), str(start + 500_000_000), "500000000", "120.0"],
        ["0", str(start + 500_000_000), str(start + 1_100_000_001), "600000001", "99.99999983333334"],
    ]))


def test_legal_beats_preserve_integer_intervals_but_do_not_change_mean(input_factory, csv_mutation):
    """逐搏只做自洽校验，不参与频谱心率均值。"""
    loaded = load_rppg(input_factory(_with_beats(rppg_input_bytes(), csv_mutation)).files)
    assert loaded.heart_rate_mean == 80.0


@pytest.mark.parametrize("column,value", [
    (0, "1"), (0, "-1"), (1, str(SENSOR_ORIGIN_NS)), (1, "true"),
    (2, str(SENSOR_ORIGIN_NS)), (3, "0"), (3, "499999999"), (3, "500000000.0"),
    (4, "0"), (4, "-1"), (4, "NaN"), (4, "Infinity"), (4, "true"),
])
def test_beat_rr_and_segment_conflicts_reject_even_valid_hr(input_factory, csv_mutation, column, value):
    """逐搏损坏不能因已有有效频谱窗被忽略。"""
    blobs = _with_beats(rppg_input_bytes(), csv_mutation)
    blobs = csv_mutation(blobs, "beat", lambda rows: rows[1].__setitem__(column, value))
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("kind", ["duplicate", "reverse", "overlap"])
def test_beat_peak_sequence_is_strict(input_factory, csv_mutation, kind):
    """逐搏重复、逆序和交叠均按原始顺序拒绝。"""
    def change(rows):
        """构造重复、逆序或与前一结果交叠的峰对。"""
        if kind == "duplicate":
            rows[2] = list(rows[1])
        elif kind == "reverse":
            rows[1], rows[2] = rows[2], rows[1]
        else:
            rows[2][1] = str(int(rows[1][2]) - 1)
            rows[2][3] = str(int(rows[2][2]) - int(rows[2][1]))
    blobs = csv_mutation(_with_beats(rppg_input_bytes(), csv_mutation), "beat", change)
    _invalid(input_factory(blobs))


def test_disjoint_segments_use_global_indices_and_mean_all_valid_windows(input_factory, csv_mutation):
    """片段可不连续编号，但样本索引全局递增且均值跨片段等权。"""
    blobs = rppg_input_bytes()
    session = json.loads(blobs["session"])
    old_range = session["segmentRanges"][0]
    split = 80
    split_time = SENSOR_ORIGIN_NS + 1 + split * 50_000_000
    old_range["lastSampleIndex"] = split - 1
    old_range["lastTimeNs"] = str(split_time - 50_000_000)
    old_range["sampleCount"] = split
    session["segmentRanges"].append({
        "segmentIndex": 2, "firstSampleIndex": split, "lastSampleIndex": 120,
        "firstTimeNs": str(split_time), "lastTimeNs": str(SENSOR_ORIGIN_NS + 6_000_000_001),
        "sampleCount": 41,
    })
    blobs["session"] = json.dumps(session).encode()
    def pulse_segments(rows):
        """将后半波形切换为跳号但合法的新片段。"""
        for row in rows[split + 1:]:
            row[0] = "2"
    blobs = csv_mutation(blobs, "pulse", pulse_segments)
    def hr_segments(rows):
        """给第二片段构造不同长度且有序的合法频谱窗。"""
        for row in rows[2:]:
            row[0] = "2"
            row[1] = str(split_time)
        rows[2][2] = str(split_time)
        rows[3][2] = str(split_time + 1)
        rows[4][2] = str(split_time + 2)
    blobs = csv_mutation(blobs, "hr", hr_segments)
    assert load_rppg(input_factory(blobs).files).heart_rate_mean == 80.0


def test_decimal_relative_time_is_not_coerced_through_absolute_float(input_factory, session_mutation):
    """一纳秒范围冲突不能经二进制浮点加法被吞掉。"""
    blobs = rppg_input_bytes()
    # 首样本只偏移 1 ns；若错误经浮点相加，此损坏会被吞掉。
    blobs = session_mutation(blobs, ("segmentRanges", 0, "firstTimeNs"), str(SENSOR_ORIGIN_NS + 2))
    _invalid(input_factory(blobs))
    first_row = list(csv.reader(io.StringIO(rppg_input_bytes()["pulse"].decode())))[1]
    assert Decimal(first_row[2]) * 1_000_000 == 1


def test_utc_nanosecond_finish_cannot_precede_start(input_factory, session_mutation):
    """UTC 墙钟也不因 datetime 的微秒截断吞掉纳秒级逆序。"""
    blobs = session_mutation(
        rppg_input_bytes(), ("startedAt",), "2026-11-27T00:00:00.000000002Z",
    )
    blobs = session_mutation(
        blobs, ("finishedAt",), "2026-11-27T00:00:00.000000001Z",
    )
    _invalid(input_factory(blobs))


def test_streaming_reads_all_windows_and_rejects_damage_at_file_end(input_factory):
    """长文件末尾也必须参与均值与完整结构校验，不套用展示读取上限。"""
    rates = tuple(60.0 + (index % 60) / 8 for index in range(2401))
    request = input_factory(heart_rates=rates)
    loaded = load_rppg(request.files)
    assert loaded.valid_window_count == len(rates)
    assert loaded.heart_rate_mean == pytest.approx(sum(rates) / len(rates), rel=1e-14)
    with request.files["hr"].open("ab") as stream:
        stream.write(b"damaged-final-record\n")
    _invalid(request)


def test_self_consistent_declared_counts_still_must_match_records(input_factory, session_mutation):
    """总数相加吻合仍不足够，合法数与拒绝数必须逐行核对。"""
    blobs = session_mutation(rppg_input_bytes(), ("sampleCounts", "validHeartRateWindows"), 2)
    blobs = session_mutation(blobs, ("sampleCounts", "rejectedHeartRateWindows"), 2)
    _invalid(input_factory(blobs))


@pytest.mark.parametrize("kind", ["duplicate", "reversed"])
def test_segment_range_identity_and_order_cannot_be_repaired(input_factory, kind):
    """元信息中的重复或逆序片段不能排序修复。"""
    blobs = rppg_input_bytes()
    session = json.loads(blobs["session"])
    original = session["segmentRanges"][0]
    other = dict(original)
    if kind == "reversed":
        other["segmentIndex"] = 1
        session["segmentRanges"] = [other, original]
    else:
        session["segmentRanges"].append(other)
    blobs["session"] = json.dumps(session).encode()
    _invalid(input_factory(blobs))
