"""验证 RPPG 的管理发布、四文件任务、消费者和统一健康查询。"""

import json
from dataclasses import dataclass
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone
from health_service.application.catalog import (
    create_model,
    create_model_version,
    publish_model_version,
    select_channel_model_version,
)
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.infrastructure.inference_adapter import clear_version_runtime_cache
from health_service.models import (
    Channel,
    ChannelModelSelection,
    ModelArtifact,
    Task,
    TaskInputFile,
    TaskMetric,
)
from redis import Redis

from tests.rppg_inputs import rppg_input_bytes

CHANNEL = "android-cn"
CHANNELS = ("android-cn", "android-intl", "ios-cn", "ios-intl", "wxapp")
PASSWORD = "Rppg-workflow-2026!strong"


@dataclass(frozen=True)
class RppgEnvironment:
    """保存隔离文件、消息流和已认证的测试客户端。"""

    owner: object  # 本用例的普通账号。
    manager: Client  # 通过管理登录取得令牌的客户端。
    client: Client  # android-cn 普通账号客户端。
    other: Client  # 其他账号客户端，用于检查文件授权。
    other_channel: Client  # 同账号其他渠道客户端。


def _json_request(client, method, path, body):
    """用真实路由发送 JSON 并保留原响应供合同断言。"""
    return getattr(client, method)(path, data=json.dumps(body), content_type="application/json")


def _login(username, channel):
    """通过登录接口获得指定渠道令牌，不把管理令牌当普通令牌。"""
    response = _json_request(Client(), "post", f"/api/v1/{channel}/auth/login", {
        "username": username, "password": PASSWORD,
    })
    assert response.status_code == 200
    return Client(HTTP_AUTHORIZATION=f"Bearer {response.json()['data']['accessToken']}")


@pytest.fixture
def rppg_environment(tmp_path):
    """使用独立 Redis 流、临时存储和 pytest 测试库，不接触现有任务。"""
    stream = f"test:rppg:{uuid4().hex}"
    redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    clear_version_runtime_cache()
    try:
        with override_settings(
            ALLOWED_HOSTS=["testserver"],
            TASK_DATA_ROOT=tmp_path / "tasks",
            MODEL_ARTIFACT_ROOT=tmp_path / "artifacts",
            INFERENCE_STREAM=stream,
            INFERENCE_GROUP=f"test:rppg-group:{uuid4().hex}",
        ):
            for channel in (*CHANNELS, "manager"):
                Channel.objects.get_or_create(label=channel)
            users = get_user_model()
            owner = users.objects.create_user(username="rppg-owner", password=PASSWORD)
            other = users.objects.create_user(username="rppg-other", password=PASSWORD)
            manager = users.objects.create_user(
                username="rppg-manager", password=PASSWORD, is_staff=True,
            )
            yield RppgEnvironment(
                owner=owner,
                manager=_login(manager.username, "manager"),
                client=_login(owner.username, CHANNEL),
                other=Client(HTTP_AUTHORIZATION=f"Bearer {issue_token_pair(other, CHANNEL).access_token}"),
                other_channel=Client(HTTP_AUTHORIZATION=f"Bearer {issue_token_pair(owner, 'wxapp').access_token}"),
            )
    finally:
        clear_version_runtime_cache()
        redis.delete(stream)
        redis.close()


def _publish_models(environment, *, selected_metrics=True):
    """通过管理 API 发布两个零制品版本，先仅选择 android-cn。"""
    client = environment.manager
    metric = _json_request(client, "post", "/api/v1/manager/metrics", {
        "code": "hr", "valueType": "number", "unit": "beats_per_minute",
    })
    assert metric.status_code == 201
    models = {}
    for source in ("active", "passive"):
        created = _json_request(client, "post", "/api/v1/manager/models", {
            "code": f"rppg.{source}.offline.hr", "name": f"RPPG {source}",
        })
        assert created.status_code == 201
        model = created.json()["data"]
        version = _json_request(
            client, "post", f"/api/v1/manager/models/{model['modelId']}/versions", {
                "version": "1.0.0", "algorithmKey": f"rppg.{source}.offline.hr.v1", "params": {},
            },
        )
        assert version.status_code == 201
        version = version.json()["data"]
        configured = _json_request(
            client, "put", f"/api/v1/manager/model-versions/{version['versionId']}/metrics",
            {"metricCodes": ["hr"] if selected_metrics else []},
        )
        assert configured.status_code == 200
        published = client.post(f"/api/v1/manager/model-versions/{version['versionId']}/publish")
        assert published.status_code == 200
        assert published.json()["data"]["publishedAt"] is not None
        selected = _json_request(
            client, "put", f"/api/v1/manager/channels/{CHANNEL}/models/{model['modelId']}/selection",
            {"versionId": version["versionId"]},
        )
        assert selected.status_code == 200
        models[source] = (model, version)
    return models


def _submit_files(environment, model_id, files, *, source, duration_ms=12001):
    """等待四份真实上传回执后提交，保留回执用于终态下载。"""
    client = environment.client
    created = _json_request(client, "post", f"/api/v1/{CHANNEL}/tasks", {"modelId": model_id})
    assert created.status_code == 201
    task_id = created.json()["data"]["taskId"]
    receipts = {}
    for logical_name, content in files.items():
        extension = "json" if logical_name == "session" else "csv"
        uploaded = client.post(f"/api/v1/{CHANNEL}/tasks/{task_id}/files", {
            "logicalName": logical_name,
            "file": SimpleUploadedFile(
                f"{logical_name}.{extension}", content,
                content_type="application/json" if extension == "json" else "text/csv",
            ),
        })
        assert uploaded.status_code == 201
        receipts[logical_name] = uploaded.json()["data"]
    submitted = _json_request(client, "post", f"/api/v1/{CHANNEL}/tasks/{task_id}/submit", {
        "measurement": {"captureMethod": "face", "captureMode": source, "durationMs": duration_ms},
    })
    assert submitted.status_code == 200
    assert submitted.json()["data"]["status"] == "SUBMITTED"
    return task_id, receipts, submitted.json()["data"]["submittedAt"]


def _download(response):
    """读取并关闭授权流式下载，比较实际保存的原文件字节。"""
    assert response.status_code == 200
    try:
        return b"".join(response.streaming_content)
    finally:
        response.close()


@pytest.mark.django_db(transaction=True)
def test_rppg_management_release_preserves_other_models_and_explicit_channels(rppg_environment):
    """零制品发布不自动开其他渠道，也不切换既有模型。"""
    env = rppg_environment
    old_model = create_model(code="existing-ppg-hr", name="已有 PPG HR", description=None)
    old_version = create_model_version(
        model_id=old_model.model_id, version="1.0.0", algorithm_key="ppg.active.offline.hr.v1", params={},
    )
    old_version = publish_model_version(version_id=old_version.version_id)
    for channel in CHANNELS:
        select_channel_model_version(
            channel=channel, model_id=old_model.model_id, version_id=old_version.version_id,
        )
    before = list(ChannelModelSelection.objects.values_list("pk", "model_id", "current_version_id"))
    models = _publish_models(env)
    assert list(ChannelModelSelection.objects.filter(model_id=old_model.model_id).values_list(
        "pk", "model_id", "current_version_id",
    )) == before
    for source, (model, version) in models.items():
        assert version["algorithmKey"] == f"rppg.{source}.offline.hr.v1"
        assert not ModelArtifact.objects.filter(model_version_id=version["versionId"]).exists()
        directory = env.client.get(f"/api/v1/{CHANNEL}/models?limit=100").json()["data"]
        item = next(item for item in directory["items"] if item["modelId"] == model["modelId"])
        assert item["versionId"] == version["versionId"]
        assert item["version"] == "1.0.0"
        assert item["isExample"] is False
        assert item["requiredInputs"] == ["session", "pulse", "hr", "beat"]
        for channel in CHANNELS[1:]:
            client = _login(env.owner.username, channel)
            directory = client.get(f"/api/v1/{channel}/models?limit=100").json()["data"]
            assert model["modelId"] not in {item["modelId"] for item in directory["items"]}
            unavailable = _json_request(client, "post", f"/api/v1/{channel}/tasks", {"modelId": model["modelId"]})
            assert unavailable.status_code == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("source", ["active", "passive"])
@pytest.mark.parametrize("selected_metrics", [True, False])
def test_rppg_real_consumer_preserves_result_measurement_and_input_downloads(
    rppg_environment, source, selected_metrics,
):
    """真实隔离执行成功时八字段、可选投影及健康记录同值，四输入不复制。"""
    env = rppg_environment
    model, version = _publish_models(env, selected_metrics=selected_metrics)[source]
    files = rppg_input_bytes(source=source, heart_rates=(70.125, 80.25, 90.75))
    task_id, receipts, submitted_at = _submit_files(env, model["modelId"], files, source=source)
    call_command("run_inference", consumer=f"rppg-{uuid4().hex}", once=True, verbosity=0)
    response = env.client.get(f"/api/v1/{CHANNEL}/tasks/{task_id}")
    assert response.status_code == 200
    detail = response.json()["data"]
    metadata = json.loads(files["session"])
    assert detail["status"] == "SUCCEEDED"
    assert detail["result"] == {
        "hr": 80.375, "sessionId": metadata["sessionId"], "source": source,
        "validWindowCount": 3, "algorithmVersion": metadata["algorithmVersion"],
        "configVersion": metadata["config"]["configVersion"],
        "termination": "target_duration", "signalStatus": "valid_heart_rate",
    }
    assert detail["measurement"] == {"captureMethod": "face", "captureMode": source, "durationMs": 12001}
    assert detail["submittedAt"] == submitted_at
    assert detail["qualityFailure"] is None
    projections = list(TaskMetric.objects.filter(task_id=task_id).values_list("numeric_value", flat=True))
    assert projections == ([80.375] if selected_metrics else [])
    record = env.client.get(f"/api/v1/{CHANNEL}/measurements/latest").json()["data"]["heartRate"]
    assert record["algorithmKey"] == version["algorithmKey"]
    assert record["versionId"] == version["versionId"]
    assert record["readings"] == [{"code": "hr", "value": 80.375, "unit": "beats_per_minute"}]
    assert record["quality"] is None
    assert record["captureMethod"] == "face"
    assert record["captureMode"] == source
    assert record["durationMs"] == 12001
    assert record["submittedAt"] == submitted_at
    today = timezone.localdate().isoformat()
    history = env.client.get(f"/api/v1/{CHANNEL}/measurements?metric=heartRate&from={today}&to={today}").json()["data"]
    assert history["total"] == 1
    assert history["items"] == [record]
    for logical_name, receipt in receipts.items():
        path = f"/api/v1/{CHANNEL}/tasks/{task_id}/files/{receipt['fileId']}/download"
        assert _download(env.client.get(path)) == files[logical_name]
        assert env.other.get(path).status_code == 404
        assert env.other_channel.get(path.replace(CHANNEL, "wxapp")).status_code == 404
    assert env.client.get(f"/api/v1/{CHANNEL}/tasks/{task_id}/outputs/hr/download").status_code == 404
    task = Task.objects.get(pk=task_id)
    assert task.capture_mode == source and task.duration_ms == 12001
    assert TaskInputFile.objects.filter(task_id=task_id).count() == 4


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("failure", ["no_windows", "empty", "corrupt", "source", "interrupted"])
def test_rppg_failed_execution_retains_inputs_and_previous_healthy_result(rppg_environment, failure):
    """合法无信号与技术错误均不生成指标，且不覆盖此前成功心率。"""
    env = rppg_environment
    models = _publish_models(env)
    active_model = models["active"][0]
    prior_id, _, _ = _submit_files(env, active_model["modelId"], rppg_input_bytes(), source="active")
    call_command("run_inference", consumer=f"rppg-{uuid4().hex}", once=True, verbosity=0)
    prior = env.client.get(f"/api/v1/{CHANNEL}/measurements/latest").json()["data"]["heartRate"]
    assert prior["taskId"] == prior_id
    files = rppg_input_bytes(
        source="passive" if failure == "source" else "active",
        heart_rates=() if failure in ("empty", "no_windows") else (70.0, 80.0, 90.0),
        empty_signal=failure == "empty",
        termination="user_stop" if failure == "interrupted" else "target_duration",
    )
    if failure == "corrupt":
        files["beat"] = b"segmentIndex,previousPeakTimestampNs,peakTimestampNs,intervalNs,heartRateBpm\n0,20,10,-10,70\n"
    duration_ms = 0 if failure == "empty" else 12001
    task_id, receipts, submitted_at = _submit_files(
        env, active_model["modelId"], files, source="active", duration_ms=duration_ms,
    )
    call_command("run_inference", consumer=f"rppg-{uuid4().hex}", once=True, verbosity=0)
    response = env.client.get(f"/api/v1/{CHANNEL}/tasks/{task_id}")
    assert response.status_code == 200
    detail = response.json()["data"]
    assert detail["status"] == "FAILED"
    assert detail["result"] is None
    assert detail["measurement"]["durationMs"] == duration_ms
    assert detail["submittedAt"] == submitted_at
    if failure in ("empty", "no_windows"):
        assert detail["failureCode"] == "INFERENCE.QUALITY_REJECTED"
        assert detail["qualityFailure"] == {"reason": "NO_VALID_SIGNAL", "details": None}
    else:
        assert detail["failureCode"] == "INFERENCE.INVALID_INPUT"
        assert detail["qualityFailure"] is None
    assert not TaskMetric.objects.filter(task_id=task_id).exists()
    assert env.client.get(f"/api/v1/{CHANNEL}/measurements/latest").json()["data"]["heartRate"] == prior
    today = timezone.localdate().isoformat()
    history = env.client.get(f"/api/v1/{CHANNEL}/measurements?metric=heartRate&from={today}&to={today}").json()["data"]
    assert history["total"] == 1 and history["items"] == [prior]
    for logical_name, receipt in receipts.items():
        path = f"/api/v1/{CHANNEL}/tasks/{task_id}/files/{receipt['fileId']}/download"
        assert _download(env.client.get(path)) == files[logical_name]
        assert env.other.get(path).status_code == 404
        assert env.other_channel.get(path.replace(CHANNEL, "wxapp")).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_rppg_known_task_recovery_keeps_non_idempotent_creation_and_upload_history(rppg_environment):
    """已知 taskId 可恢复草稿，但创建及同名重传不会去重或重放成功。"""
    env = rppg_environment
    model = _publish_models(env)["active"][0]
    created = [_json_request(env.client, "post", f"/api/v1/{CHANNEL}/tasks", {"modelId": model["modelId"]}) for _ in range(2)]
    assert [response.status_code for response in created] == [201, 201]
    task_id, other_id = [response.json()["data"]["taskId"] for response in created]
    assert task_id != other_id
    files = rppg_input_bytes()
    receipts = []
    for name in ("session", "session", "pulse", "hr", "beat"):
        extension = "json" if name == "session" else "csv"
        response = env.client.post(f"/api/v1/{CHANNEL}/tasks/{task_id}/files", {
            "logicalName": name, "file": SimpleUploadedFile(f"{name}.{extension}", files[name]),
        })
        assert response.status_code == 201
        receipts.append(response.json()["data"])
    assert receipts[0]["fileId"] != receipts[1]["fileId"]
    detail = env.client.get(f"/api/v1/{CHANNEL}/tasks/{task_id}").json()["data"]
    assert detail["status"] == "DRAFT" and "selectedInputs" not in detail
    assert TaskInputFile.objects.filter(task_id=task_id, logical_name="session").count() == 2
    assert TaskInputFile.objects.filter(task_id=task_id, logical_name="session", is_selected=True).count() == 1
    body = {"measurement": {"captureMethod": "face", "captureMode": "active", "durationMs": 12001}}
    submit_path = f"/api/v1/{CHANNEL}/tasks/{task_id}/submit"
    assert _json_request(env.client, "post", submit_path, body).status_code == 200
    assert _json_request(env.client, "post", submit_path, body).status_code == 409
    call_command("run_inference", consumer=f"rppg-{uuid4().hex}", once=True, verbosity=0)
    assert _json_request(env.client, "post", submit_path, body).status_code == 409
    blocked = env.client.post(f"/api/v1/{CHANNEL}/tasks/{task_id}/files", {
        "logicalName": "session", "file": SimpleUploadedFile("session.json", files["session"]),
    })
    assert blocked.status_code == 409
    for receipt in receipts[:2]:
        assert _download(env.client.get(
            f"/api/v1/{CHANNEL}/tasks/{task_id}/files/{receipt['fileId']}/download",
        )) == files["session"]
    assert Task.objects.get(pk=other_id).status == "DRAFT"


@pytest.mark.django_db(transaction=True)
def test_rppg_openapi_advertises_face_nonnegative_duration_and_legacy_optional_measurement(rppg_environment):
    """实际 OpenAPI 响应与面部零时长、旧客户端可缺省合同一致。"""
    response = rppg_environment.client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    schemas = response.json()["components"]["schemas"]
    measurement = schemas["SubmitMeasurementRequest"]
    properties = measurement["properties"]
    assert "face" in properties["captureMethod"]["enum"]
    assert set(properties["captureMode"]["enum"]) == {"active", "passive"}
    assert properties["durationMs"]["minimum"] == 0
    assert properties["durationMs"]["maximum"] == 2**63 - 1
    assert set(measurement["required"]) == {"captureMethod", "captureMode", "durationMs"}
    assert "measurement" not in schemas["SubmitTaskRequest"].get("required", [])
