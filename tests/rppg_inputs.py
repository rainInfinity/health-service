"""生成与 Android v2 编码器一致的四文件工程样例，不代表医学验证数据。"""

import csv
import io
import json
from decimal import Decimal

SENSOR_ORIGIN_NS = 9_007_199_254_740_993
PULSE_HEADER = "segmentIndex,sampleIndex,timeMs,value"
HR_HEADER = "segmentIndex,windowStartNs,windowEndNs,heartRateBpm,valid,reason,spectralSnrDb"
BEAT_HEADER = "segmentIndex,previousPeakTimestampNs,peakTimestampNs,intervalNs,heartRateBpm"


def _csv_bytes(header: str, rows: list[tuple[object, ...]]) -> bytes:
    """按标准 CSV 规则编码表头及记录，保留引号与多行原因。"""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header.split(","))
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def rppg_input_bytes(
    *,
    source: str = "active",
    heart_rates: tuple[float, ...] = (70.0, 80.0, 90.0),
    termination: str = "target_duration",
    empty_signal: bool = False,
) -> dict[str, bytes]:
    """返回 session/pulse/hr/beat；空心率产生合法拒绝窗，空信号产生三个仅表头文件。"""
    config = {
        "configVersion": "rppg-experiment-v2-3s",
        "reviewStatus": "pending-review",
        "colorAssumptionId": "BT601_LIMITED_V1",
        "cameraRequest": {
            "lensFacing": "front", "preferredWidthPx": 640, "preferredHeightPx": 480,
            "preferredFps": 30.0, "exposureAuto": True, "whiteBalanceAuto": True,
            "focusAuto": True, "exposureLocked": False, "whiteBalanceLocked": False,
            "torchEnabled": False,
        },
        "observationTimeoutNanos": 5_000_000_000,
        "targetMeasurementDurationNanos": 30_000_000_000,
        "faceReadiness": {
            "minimumFaceWidthFraction": 0.25, "maximumYawDegrees": 20.0,
            "maximumPitchDegrees": 20.0, "maximumRollDegrees": 25.0,
            "minimumRoiCoverageFraction": 0.95, "requiredContinuousNanos": 1_000_000_000,
            "maximumAdjacentValidGapNanos": 200_000_000,
            "maximumCenterShiftFaceWidths": 0.5, "minimumFaceScaleRatio": 0.65,
            "maximumFaceScaleRatio": 1.55, "maximumAspectRatioChangeFraction": 0.4,
        },
        "resamplingRateHz": 20.0, "maximumInterpolationGapNanos": 100_000_000,
        "posWindowNanos": 1_600_000_000, "filterStartupExclusionNanos": 2_000_000_000,
        "bandpassLowHz": 0.75, "bandpassHighHz": 3.0,
        "minimumHeartRateBpm": 45.0, "maximumHeartRateBpm": 180.0,
        "heartRateWindowNanos": 3_000_000_000, "heartRateStepNanos": 1_000_000_000,
        "minimumHeartRateSnrDb": 3.0,
        "heartRateQuality": {
            "version": "hann-main-lobe-log-parabolic-v1", "windowFunction": "symmetric-hann",
            "snrPowerBand": "search-range-bin-centers", "snrMainLobeHalfWidthBins": 2.0,
            "snrMainLobeHalfWidthHz": 40.0 / 59.0,
        },
        "beatDetection": {
            "version": "rppg-beat-experiment-v1", "prominenceWindowNanos": 2_000_000_000,
            "minimumProminence": 1e-6, "prominenceRangeFraction": 0.35,
            "refractoryNanos": 250_000_000, "maximumIntervalChangeFraction": 0.2,
            "resultTimeoutNanos": 2_500_000_000, "maximumSamplePeriodDeviationFraction": 0.1,
            "minimumHeartRateBpm": 45.0, "maximumHeartRateBpm": 180.0,
        },
        "realtimeBatchNanos": 200_000_000, "realtimeBufferNanos": 15_000_000_000,
    }
    camera_config = {
        "cameraId": "front-camera", "targetResolution": {"width": 640.0, "height": 480.0},
        "targetFps": 30.0, "torchEnabled": False,
        "exposure": {"mode": "auto", "compensationIndex": None, "timeNanos": None,
                     "iso": None, "locked": False},
        "whiteBalance": {"mode": "auto", "locked": False},
        "focus": {"mode": "auto", "distanceDiopters": None},
    }
    pulse_rows: list[tuple[object, ...]] = []
    hr_rows: list[tuple[object, ...]] = []
    ranges = []
    if not empty_signal:
        end_offset = (len(heart_rates) + 3) * 1_000_000_000 + 1
        for index, offset in enumerate(range(1, end_offset + 1, 50_000_000)):
            pulse_rows.append((0, index, str(Decimal(offset) / Decimal(1_000_000)),
                               (index % 7 - 3) / 10.0))
        for index, rate in enumerate(heart_rates):
            start = SENSOR_ORIGIN_NS + 1 + index * 1_000_000_000
            hr_rows.append((0, start, start + 3_000_000_000, rate, "true", "", -10.0 + index))
        start = SENSOR_ORIGIN_NS + 1 + len(heart_rates) * 1_000_000_000
        hr_rows.append((0, start, start + 3_000_000_000, "", "false",
                        '工程拒绝,含"引号"\n及换行', ""))
        ranges.append({
            "segmentIndex": 0, "firstSampleIndex": 0, "lastSampleIndex": len(pulse_rows) - 1,
            "firstTimeNs": str(SENSOR_ORIGIN_NS + 1),
            "lastTimeNs": str(SENSOR_ORIGIN_NS + end_offset), "sampleCount": len(pulse_rows),
        })
    valid_count = 0 if empty_signal else len(heart_rates)
    session = {
        "schemaVersion": "rppg-session-v2", "algorithmVersion": "native-rppg-engineering-v2",
        "sessionId": "engineering-rppg-session", "source": source,
        "sensorTimeOriginNs": str(SENSOR_ORIGIN_NS),
        "startedAt": "2026-11-27T00:00:00.000Z", "finishedAt": "2026-11-27T00:00:30.000Z",
        "config": config,
        "cameraSummary": {
            "cameraId": "front-camera", "requestedConfig": camera_config,
            "submittedConfig": camera_config, "adjustments": [],
            "actualFrame": None if empty_signal else {
                "width": 640, "height": 480,
                "crop": {"left": 0, "top": 0, "width": 640, "height": 480},
                "sensorOrientationDegrees": 90, "mirrored": False,
            },
            "observedFps": None if empty_signal else 30.0,
        },
        "termination": termination,
        "signalStatus": "valid_heart_rate" if valid_count else (
            "no_waveform" if empty_signal else "no_valid_heart_rate"
        ),
        "sampleCounts": {
            "pulseSamples": len(pulse_rows), "heartRateWindows": len(hr_rows),
            "validHeartRateWindows": valid_count,
            "rejectedHeartRateWindows": len(hr_rows) - valid_count,
        },
        "segmentRanges": ranges, "complete": True,
    }
    return {
        "session": (json.dumps(session, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"),
        "pulse": _csv_bytes(PULSE_HEADER, pulse_rows),
        "hr": _csv_bytes(HR_HEADER, hr_rows),
        "beat": _csv_bytes(BEAT_HEADER, []),
    }
