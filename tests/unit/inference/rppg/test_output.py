"""独立校验八字段、来源、数值类型、指标和零输出文件合同。"""

import math
from dataclasses import replace
from decimal import Decimal

import pytest
from health_inference.exceptions import InferenceError
from health_inference.registry import get_algorithm
from health_inference.types import InferenceOutput, VersionResources


def _definition(source="active"):
    """取得正式注册算法的独立结果校验器。"""
    return get_algorithm(f"rppg.{source}.offline.hr.v1")


def _output(source="active", hr=80.375):
    """构造无评分、无文件且八字段完整的成功载荷。"""
    return InferenceOutput(
        payload={
            "hr": hr, "sessionId": "session-id", "source": source, "validWindowCount": 3,
            "algorithmVersion": "native-v2", "configVersion": "config-v2",
            "termination": "target_duration", "signalStatus": "valid_heart_rate",
        },
        metrics={"hr": hr}, output_files={},
    )


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("hr", [80, 80.375, 1e308, 5e-324])
def test_validator_accepts_only_finite_positive_native_numbers(source, hr):
    """合同允许有限正整数及原生浮点值，不擅自限制显示范围。"""
    _definition(source).result_validator(_output(source, hr))


@pytest.mark.parametrize("hr", [
    True, False, "80", Decimal(80), None, 0, -1, math.nan, math.inf, -math.inf, 10**1000,
])
@pytest.mark.parametrize("location", ["payload", "metrics", "both"])
def test_invalid_hr_types_or_values_are_never_coerced(hr, location):
    """指标和载荷任一非法数值均不可被自动转换。"""
    output = _output()
    payload, metrics = dict(output.payload), dict(output.metrics)
    if location in ("payload", "both"):
        payload["hr"] = hr
    if location in ("metrics", "both"):
        metrics["hr"] = hr
    with pytest.raises(InferenceError) as error:
        _definition().result_validator(replace(output, payload=payload, metrics=metrics))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("field,value", [
    ("source", "passive"), ("source", True), ("source", None),
    ("validWindowCount", 0), ("validWindowCount", -1), ("validWindowCount", 3.0),
    ("validWindowCount", "3"), ("validWindowCount", True), ("validWindowCount", 2**63),
    ("signalStatus", "no_waveform"), ("signalStatus", "no_valid_heart_rate"),
    ("termination", "user_stop"), ("termination", "page_left"),
    ("termination", "app_background"), ("termination", "interrupted"),
    ("termination", []), ("termination", None),
    ("sessionId", ""), ("sessionId", "  "), ("sessionId", 8),
    ("algorithmVersion", None), ("configVersion", False),
])
def test_payload_metadata_cannot_be_forged(field, value):
    """来源、信号状态、正常结束原因及追溯身份都不可放宽。"""
    output = _output()
    payload = dict(output.payload)
    payload[field] = value
    with pytest.raises(InferenceError) as error:
        _definition().result_validator(replace(output, payload=payload))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("field", [
    "hr", "sessionId", "source", "validWindowCount", "algorithmVersion", "configVersion",
    "termination", "signalStatus",
])
def test_every_success_field_is_required(field):
    """八字段必须全部存在，不能部分保存成功。"""
    output = _output()
    payload = dict(output.payload)
    del payload[field]
    with pytest.raises(InferenceError) as error:
        _definition().result_validator(replace(output, payload=payload))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("change", [
    "quality", "extra_payload", "missing_metric", "extra_metric", "metric_mismatch", "output_file",
    "payload_not_mapping", "metrics_not_mapping", "files_not_mapping",
])
def test_extra_contract_fields_and_different_metrics_are_rejected(tmp_path, change):
    """拒绝评分、私有路径、额外指标、不一致值及输出文件副本。"""
    output = _output()
    payload, metrics, files = dict(output.payload), dict(output.metrics), {}
    if change == "quality":
        payload["quality"] = {"score": 100, "threshold": 70}
    elif change == "extra_payload":
        payload["privatePath"] = "/must/not/be/published"
    elif change == "missing_metric":
        metrics = {}
    elif change == "extra_metric":
        metrics["br"] = 16
    elif change == "metric_mismatch":
        metrics["hr"] += 1e-8
    elif change == "output_file":
        files["processed_ppg"] = tmp_path / "copy.csv"
    elif change == "payload_not_mapping":
        payload = []
    elif change == "metrics_not_mapping":
        metrics = []
    else:
        files = []
    with pytest.raises(InferenceError) as error:
        _definition().result_validator(InferenceOutput(payload, metrics, files))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("source", ["active", "passive"])
def test_source_binding_is_independent_for_executor_and_result_validator(source):
    """结果校验器自身绑定来源，不依赖执行器曾做过校验。"""
    other = "passive" if source == "active" else "active"
    with pytest.raises(InferenceError) as error:
        _definition(source).result_validator(_output(other))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("source", ["active", "passive"])
def test_runtime_calls_independent_validator_after_executor(input_factory, source):
    """通用运行入口仍会检查执行器返回的篡改结果。"""
    definition = _definition(source)
    bad = _output(source)
    payload = dict(bad.payload)
    payload["quality"] = {"score": 100}
    tampered = replace(definition, resource_factory=lambda _: lambda request: replace(bad, payload=payload))
    runtime = tampered.create_runtime(VersionResources({}, {}))
    with pytest.raises(InferenceError) as error:
        runtime.run(input_factory(source=source))
    assert error.value.code == "RESULT.INVALID_OUTPUT"


@pytest.mark.parametrize("source", ["active", "passive"])
def test_both_normal_terminations_and_equal_int_float_metrics_are_legal(source):
    """正常结束的合法类型及数值一致性不因整数浮点表示不同而拒绝。"""
    output = _output(source, 80)
    payload = dict(output.payload)
    payload["termination"] = "observation_timeout"
    _definition(source).result_validator(replace(output, payload=payload, metrics={"hr": 80.0}))
