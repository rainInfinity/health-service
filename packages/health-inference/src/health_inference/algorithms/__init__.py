"""导入并注册仓库内置的正式算法。"""

from health_inference.algorithms.ppg_acc_active_offline_all_v1 import (
    PPG_ACC_ACTIVE_OFFLINE_ALL_V1,
)
from health_inference.algorithms.ppg_acc_active_offline_bp_v1 import (
    PPG_ACC_ACTIVE_OFFLINE_BP_V1,
)
from health_inference.algorithms.ppg_active_offline_all_v2 import (
    PPG_ACTIVE_OFFLINE_ALL_V2,
)
from health_inference.algorithms.ppg_active_offline_br_v1 import (
    PPG_ACTIVE_OFFLINE_BR_V1,
)
from health_inference.algorithms.ppg_active_offline_diabetes_v1 import (
    PPG_ACTIVE_OFFLINE_DIABETES_V1,
)
from health_inference.algorithms.ppg_active_offline_hr_v1 import (
    PPG_ACTIVE_OFFLINE_HR_V1,
)
from health_inference.algorithms.ppg_active_offline_spo2_v1 import (
    PPG_ACTIVE_OFFLINE_SPO2_V1,
)
from health_inference.algorithms.rppg_active_offline_hr_v1 import (
    RPPG_ACTIVE_OFFLINE_HR_V1,
)
from health_inference.algorithms.rppg_passive_offline_hr_v1 import (
    RPPG_PASSIVE_OFFLINE_HR_V1,
)
from health_inference.registry import register_algorithm

register_algorithm(PPG_ACTIVE_OFFLINE_HR_V1)
register_algorithm(PPG_ACTIVE_OFFLINE_BR_V1)
register_algorithm(PPG_ACC_ACTIVE_OFFLINE_BP_V1)
register_algorithm(PPG_ACTIVE_OFFLINE_DIABETES_V1)
register_algorithm(PPG_ACTIVE_OFFLINE_SPO2_V1)
register_algorithm(PPG_ACTIVE_OFFLINE_ALL_V2)
register_algorithm(PPG_ACC_ACTIVE_OFFLINE_ALL_V1)
register_algorithm(RPPG_ACTIVE_OFFLINE_HR_V1)
register_algorithm(RPPG_PASSIVE_OFFLINE_HR_V1)
