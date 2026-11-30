"""复用双来源的无状态 RPPG 汇总与成功结果校验。"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from health_inference.exceptions import InferenceError, QualityRejectedError
from health_inference.quality import QualityRejection, QualityRejectionReason
from health_inference.types import InferenceInput, InferenceOutput
from health_inference.utils.rppg_input import load_rppg
from health_inference.utils.rppg_session import LONG_MAX, NORMAL_TERMINATIONS

_PAYLOAD_FIELDS = frozenset({
    "hr", "sessionId", "source", "validWindowCount", "algorithmVersion", "configVersion",
    "termination", "signalStatus",
})


def _positive_number(value: object) -> bool:
    """仅允许可表示为有限正数的原生整数和浮点值。"""
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:
        return False


def _nonempty_text(value: object) -> bool:
    """拒绝缺失、空白或非字符串的结果身份。"""
    return type(value) is str and bool(value.strip())


@dataclass(frozen=True, slots=True)
class RPPGHeartRate:
    """将预期来源不可变绑定至执行器及校验器，不保存单次调用数据。"""

    expected_source: str  # 当前算法固定接受的 active 或 passive 来源。

    def execute(self, inference_input: InferenceInput) -> InferenceOutput:
        """先完整校验输入，再检查上传资格和信号，最后组织八字段成功结果。"""
        loaded = load_rppg(inference_input.files)
        session = loaded.session
        if session.source != self.expected_source or session.termination not in NORMAL_TERMINATIONS:
            raise InferenceError("INFERENCE.INVALID_INPUT", "推理输入无效")
        if loaded.valid_window_count == 0:
            raise QualityRejectedError(QualityRejection(QualityRejectionReason.NO_VALID_SIGNAL, None))
        output = InferenceOutput(
            payload={
                "hr": loaded.heart_rate_mean,
                "sessionId": session.session_id,
                "source": session.source,
                "validWindowCount": loaded.valid_window_count,
                "algorithmVersion": session.algorithm_version,
                "configVersion": session.config["configVersion"],
                "termination": session.termination,
                "signalStatus": session.signal_status,
            },
            metrics={"hr": loaded.heart_rate_mean},
            output_files={},
        )
        self.validate_output(output)
        return output

    def validate_output(self, output: InferenceOutput) -> None:
        """独立拒绝错来源、伪造评分、错误类型、指标偏离及任何输出文件。"""
        if not isinstance(output, InferenceOutput):
            raise InferenceError("RESULT.INVALID_OUTPUT", "算法结果格式无效")
        payload, metrics, files = output.payload, output.metrics, output.output_files
        if (
            not isinstance(payload, Mapping) or set(payload) != _PAYLOAD_FIELDS
            or not isinstance(metrics, Mapping) or set(metrics) != {"hr"}
            or not isinstance(files, Mapping) or bool(files)
        ):
            raise InferenceError("RESULT.INVALID_OUTPUT", "算法结果格式无效")
        if (
            not _positive_number(payload["hr"])
            or not _positive_number(metrics["hr"])
            or payload["hr"] != metrics["hr"]
            or type(payload["validWindowCount"]) is not int
            or not 0 < payload["validWindowCount"] <= LONG_MAX
            or type(payload["source"]) is not str or payload["source"] != self.expected_source
            or type(payload["termination"]) is not str or payload["termination"] not in NORMAL_TERMINATIONS
            or type(payload["signalStatus"]) is not str or payload["signalStatus"] != "valid_heart_rate"
            or any(not _nonempty_text(payload[key]) for key in ("sessionId", "algorithmVersion", "configVersion"))
        ):
            raise InferenceError("RESULT.INVALID_OUTPUT", "算法结果格式无效")

