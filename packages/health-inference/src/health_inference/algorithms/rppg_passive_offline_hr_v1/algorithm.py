"""装配并公开正式无扰面部 RPPG HR v1 算法契约。"""

from collections.abc import Mapping

from health_inference.exceptions import InferenceError
from health_inference.types import (
    AlgorithmDefinition,
    InferenceExecutor,
    MetricContract,
    VersionResources,
)
from health_inference.utils.rppg_hr import RPPGHeartRate

ALGORITHM_KEY = "rppg.passive.offline.hr.v1"
_IMPLEMENTATION = RPPGHeartRate("passive")


def _validate_parameters(params: Mapping[str, object]) -> None:
    """拒绝改变手机冻结结果解释的任何模型参数。"""
    if not isinstance(params, Mapping) or params:
        raise InferenceError("INFERENCE.INVALID_PARAMETERS", "该算法版本不接受参数")


def _create_runtime(_: VersionResources) -> InferenceExecutor:
    """为零制品版本提供固定无扰来源的无状态执行器。"""
    return _IMPLEMENTATION.execute


RPPG_PASSIVE_OFFLINE_HR_V1 = AlgorithmDefinition(
    key=ALGORITHM_KEY,
    is_example=False,
    required_inputs=("session", "pulse", "hr", "beat"),
    required_artifacts=(),
    input_extensions={
        "session": frozenset({"json"}),
        "pulse": frozenset({"csv"}),
        "hr": frozenset({"csv"}),
        "beat": frozenset({"csv"}),
    },
    artifact_extensions={},
    required_profile_fields=(),
    parameter_validator=_validate_parameters,
    result_validator=_IMPLEMENTATION.validate_output,
    resource_factory=_create_runtime,
    metric_contracts=(MetricContract("hr", "number", "beats_per_minute"),),
)
