"""通过正式注册入口验证 RPPG 统计、失败合同及跨任务隔离。"""

import math
from dataclasses import replace

import pytest
from health_inference.exceptions import InferenceError, QualityRejectedError
from health_inference.failures import safe_failure_fields
from health_inference.quality import QualityRejectionReason
from health_inference.registry import get_algorithm
from health_inference.types import MetricContract, VersionResources

from tests.rppg_inputs import SENSOR_ORIGIN_NS, rppg_input_bytes


def _runtime(source):
    """从正式注册表创建零制品、空参数的真实可复用运行资源。"""
    return get_algorithm(f"rppg.{source}.offline.hr.v1").create_runtime(VersionResources({}, {}))


@pytest.mark.parametrize("source", ["active", "passive"])
def test_registered_definition_is_formal_four_input_zero_artifact_hr(source):
    """两算法保持独立来源、四输入和唯一 hr 指标合同。"""
    definition = get_algorithm(f"rppg.{source}.offline.hr.v1")
    assert definition.is_example is False
    assert definition.required_inputs == ("session", "pulse", "hr", "beat")
    assert definition.required_artifacts == ()
    assert definition.required_profile_fields == ()
    assert definition.input_extensions == {
        "session": frozenset({"json"}), "pulse": frozenset({"csv"}),
        "hr": frozenset({"csv"}), "beat": frozenset({"csv"}),
    }
    assert definition.artifact_extensions == {}
    assert definition.metric_contracts == (MetricContract("hr", "number", "beats_per_minute"),)
    definition.validate_params({})
    with pytest.raises(InferenceError) as error:
        definition.create_runtime(VersionResources({"minimumSnr": -100}, {}))
    assert error.value.code == "INFERENCE.INVALID_PARAMETERS"
    with pytest.raises(InferenceError) as error:
        definition.create_runtime(VersionResources({}, {"placeholder": "unused"}))
    assert error.value.code == "INFERENCE.INVALID_ARTIFACT"


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("rates", [
    (70.0, 80.0, 90.0), (70.125, 80.25, 90.75), (71.12345678901234,),
    (1.0, 1000.1234567890123), (1e308, 1e308), (5e-324,),
])
def test_real_entry_only_averages_valid_windows_at_original_precision(input_factory, source, rates):
    """有效窗等权均值保留原精度，拒绝窗与 SNR 不改变结果。"""
    request = input_factory(source=source, heart_rates=rates)
    output = _runtime(source).run(request)
    expected = rates[0] if len(rates) == 1 else math.fsum(rate / len(rates) for rate in rates)
    assert output.payload == {
        "hr": pytest.approx(expected, rel=1e-15, abs=0.0),
        "sessionId": "engineering-rppg-session", "source": source,
        "validWindowCount": len(rates), "algorithmVersion": "native-rppg-engineering-v2",
        "configVersion": "rppg-experiment-v2-3s", "termination": "target_duration",
        "signalStatus": "valid_heart_rate",
    }
    assert output.metrics == {"hr": output.payload["hr"]}
    assert output.output_files == {}
    assert not request.output_dir.exists()


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("termination", ["target_duration", "observation_timeout"])
def test_both_normal_terminations_with_signal_succeed(input_factory, source, termination):
    """正式到时及正常观察超时都具备上传资格。"""
    output = _runtime(source).run(input_factory(source=source, termination=termination))
    assert output.payload["termination"] == termination
    assert output.payload["hr"] == 80.0


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("termination", ["user_stop", "page_left", "app_background", "interrupted"])
@pytest.mark.parametrize("empty_signal", [False, True])
def test_premature_termination_is_input_failure_not_partial_success(
    input_factory, source, termination, empty_signal,
):
    """四种提前结束即使有心率也不能生成部分成功。"""
    request = input_factory(source=source, termination=termination, empty_signal=empty_signal)
    with pytest.raises(InferenceError) as error:
        _runtime(source).run(request)
    assert error.value.code == "INFERENCE.INVALID_INPUT"
    assert not isinstance(error.value, QualityRejectedError)
    assert safe_failure_fields(error.value) == ("INFERENCE.INVALID_INPUT", "推理输入无效", None)
    assert not request.output_dir.exists()


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("empty_signal", [False, True])
@pytest.mark.parametrize("termination", ["target_duration", "observation_timeout"])
def test_normal_no_signal_reuses_unscored_quality_contract(
    input_factory, source, empty_signal, termination,
):
    """正常完成无心率沿用 NO_VALID_SIGNAL 且绝不虚构评分。"""
    request = input_factory(source=source, heart_rates=(), empty_signal=empty_signal, termination=termination)
    with pytest.raises(QualityRejectedError) as error:
        _runtime(source).run(request)
    assert error.value.rejection.reason is QualityRejectionReason.NO_VALID_SIGNAL
    assert error.value.rejection.details is None
    code, _, _ = safe_failure_fields(error.value)
    assert code == "INFERENCE.QUALITY_REJECTED"
    assert not request.output_dir.exists()


@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("empty_signal", [False, True])
def test_source_is_bound_even_for_no_signal(input_factory, source, empty_signal):
    """来源不匹配比无信号更早判定为技术失败。"""
    other = "passive" if source == "active" else "active"
    with pytest.raises(InferenceError) as error:
        _runtime(source).run(input_factory(source=other, empty_signal=empty_signal))
    assert error.value.code == "INFERENCE.INVALID_INPUT"
    assert not isinstance(error.value, QualityRejectedError)


@pytest.mark.parametrize("corruption", ["beat", "pulse", "counts", "status"])
def test_all_files_are_validated_before_no_signal(
    input_factory, session_mutation, corruption,
):
    """完整四文件一致性检查必须先于质量结论。"""
    blobs = rppg_input_bytes(heart_rates=(), empty_signal=corruption == "counts")
    if corruption == "beat":
        blobs["beat"] += b"0,1,2,9,60.0\n"
    elif corruption == "pulse":
        blobs["pulse"] += b"malformed\n"
    elif corruption == "counts":
        blobs = session_mutation(blobs, ("sampleCounts", "pulseSamples"), 1)
    else:
        blobs = session_mutation(blobs, ("signalStatus",), "no_waveform")
    with pytest.raises(InferenceError) as error:
        _runtime("active").run(input_factory(blobs))
    assert error.value.code == "INFERENCE.INVALID_INPUT"
    assert not isinstance(error.value, QualityRejectedError)


def test_valid_beats_cannot_replace_missing_spectral_hr(input_factory, csv_mutation):
    """合法逐搏不能成为无有效频谱窗口的替代读数。"""
    blobs = rppg_input_bytes(heart_rates=())
    start = SENSOR_ORIGIN_NS + 1
    blobs = csv_mutation(blobs, "beat", lambda rows: rows.append([
        "0", str(start), str(start + 500_000_000), "500000000", "120.0",
    ]))
    with pytest.raises(QualityRejectedError) as error:
        _runtime("active").run(input_factory(blobs))
    assert error.value.rejection.details is None


def test_beat_snr_and_old_frozen_config_do_not_reweight_or_reject(
    input_factory, csv_mutation, session_mutation,
):
    """不按服务器默认配置、逐搏或 SNR 重算原生有效性。"""
    blobs = rppg_input_bytes(heart_rates=(70.0, 80.0, 90.0))
    blobs = session_mutation(blobs, ("config", "configVersion"), "older-reviewed-elsewhere-config")
    blobs = session_mutation(blobs, ("config", "heartRateWindowNanos"), 6_000_000_000)
    blobs = session_mutation(blobs, ("config", "minimumHeartRateSnrDb"), 1000.0)
    start = SENSOR_ORIGIN_NS + 1
    blobs = csv_mutation(blobs, "beat", lambda rows: rows.append([
        "0", str(start), str(start + 500_000_000), "500000000", "999.999",
    ]))
    output = _runtime("active").run(input_factory(blobs))
    assert output.payload["hr"] == 80.0
    assert output.payload["configVersion"] == "older-reviewed-elsewhere-config"
    assert "quality" not in output.payload


@pytest.mark.parametrize("source", ["active", "passive"])
def test_reused_runtime_has_no_cross_call_signal_result_or_file_state(input_factory, source):
    """先成功再质量拒绝及输入失败，随后新结果不继承旧调用状态。"""
    runtime = _runtime(source)
    first = runtime.run(input_factory(source=source, heart_rates=(123.456789,)))
    rejected = input_factory(source=source, empty_signal=True)
    with pytest.raises(QualityRejectedError):
        runtime.run(rejected)
    broken = input_factory(source=source)
    broken.files["beat"].write_bytes(b"broken")
    with pytest.raises(InferenceError) as error:
        runtime.run(broken)
    assert error.value.code == "INFERENCE.INVALID_INPUT"
    last = runtime.run(input_factory(source=source, heart_rates=(60.125, 61.125)))
    assert first.payload["hr"] == 123.456789
    assert first.payload["validWindowCount"] == 1
    assert last.payload["hr"] == 60.625
    assert last.payload["validWindowCount"] == 2
    assert first.payload is not last.payload
    assert first.metrics is not last.metrics
    assert first.output_files == last.output_files == {}
    assert not rejected.output_dir.exists() and not broken.output_dir.exists()


def test_runtime_rejects_params_before_execution(input_factory):
    """任务参数不得绕过零参数版本冻结边界。"""
    request = replace(input_factory(), params={"quality": 0})
    with pytest.raises(InferenceError) as error:
        _runtime("active").run(request)
    assert error.value.code == "INFERENCE.INVALID_PARAMETERS"


@pytest.mark.parametrize("params", [None, [], (), "", 0, False, {"quality": 0}])
def test_only_an_empty_mapping_is_a_legal_parameter_set(params):
    """直接算法合同拒绝空但非映射的参数，不依赖管理 API 归一化。"""
    definition = get_algorithm("rppg.active.offline.hr.v1")
    with pytest.raises(InferenceError) as error:
        definition.validate_params(params)
    assert error.value.code == "INFERENCE.INVALID_PARAMETERS"
