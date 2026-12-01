"""验证普通反馈 HTTP 边界、归属隔离及北京时间投影。"""

import json
from datetime import UTC, datetime

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from health_service.application.feedbacks import create_feedback, reply_feedback
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import Feedback


@pytest.fixture
def actors():
    """建立账号并通过实际签发器获取各渠道令牌。"""
    users = get_user_model()
    user = users.objects.create_user(username="feedback-api-user")
    other = users.objects.create_user(username="feedback-api-other")
    manager = users.objects.create_user(username="feedback-api-manager", is_staff=True)
    return user, other, manager, {
        "android": issue_token_pair(user, "android-cn").access_token,
        "wxapp": issue_token_pair(user, "wxapp").access_token,
        "other": issue_token_pair(other, "android-cn").access_token,
    }


def _request(client, method, path, token=None, payload=None):
    """发送带可选 Bearer 的 JSON 请求。"""
    headers = {} if token is None else {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    if payload is None:
        return getattr(client, method)(path, **headers)
    return getattr(client, method)(path, data=json.dumps(payload), content_type="application/json", **headers)


@pytest.mark.django_db(transaction=True)
def test_create_list_detail_and_single_reply_use_public_projection(actors):
    """提交201、列表与详情一致，回复仅公开正文和北京时间。"""
    user, _, manager, tokens = actors
    client = Client()
    created = _request(client, "post", "/api/v1/android-cn/feedbacks", tokens["android"], {"category": "problem", "content": "  私密反馈\n", "contact": " contact@example.test ", "appVersion": " 1.2 "})
    assert created.status_code == 201
    assert created.json()["code"] == "OK"
    assert created.json()["requestId"] == created["X-Request-ID"]
    data = created.json()["data"]
    assert set(data) == {"feedbackId", "category", "content", "contact", "appVersion", "channel", "createdAt", "reply"}
    assert data["content"] == "私密反馈" and data["contact"] == "contact@example.test"
    assert data["appVersion"] == "1.2" and data["reply"] is None
    assert data["channel"] == "android-cn"
    stored = Feedback.objects.get(pk=data["feedbackId"])
    assert stored.user_id == user.pk
    moment = datetime(2026, 11, 30, 1, 2, 3, tzinfo=UTC)
    Feedback.objects.filter(pk=stored.pk).update(created_at=moment)
    path = f"/api/v1/android-cn/feedbacks/{stored.pk}"
    detail = _request(client, "get", path, tokens["android"])
    assert detail.status_code == 200
    assert detail.json()["data"]["createdAt"] == "2026-11-30 09:02:03"
    reply_feedback(feedback_id=stored.pk, manager_id=manager.pk, content="官方答复")
    Feedback.objects.filter(pk=stored.pk).update(replied_at=moment)
    detail = _request(client, "get", path, tokens["android"])
    listed = _request(client, "get", "/api/v1/android-cn/feedbacks", tokens["android"])
    assert listed.status_code == 200
    assert listed.json()["data"] == {"items": [detail.json()["data"]], "total": 1, "offset": 0, "limit": 20}
    assert detail.json()["data"]["reply"] == {"content": "官方答复", "repliedAt": "2026-11-30 09:02:03"}
    assert not any(key in detail.json()["data"] for key in ("status", "repliedBy", "userId", "replies"))
    empty = _request(client, "get", "/api/v1/android-cn/feedbacks?offset=100&limit=1", tokens["android"])
    assert empty.json()["data"] == {"items": [], "total": 1, "offset": 100, "limit": 1}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("channel", ["android-cn", "android-intl", "ios-cn", "ios-intl", "wxapp"])
def test_all_ordinary_channels_accept_feedback_and_blank_optionals(actors, channel):
    """五个普通渠道都可提交，可选空白统一保存为空。"""
    user, _, _, _ = actors
    token = issue_token_pair(user, channel).access_token
    response = _request(Client(), "post", f"/api/v1/{channel}/feedbacks", token, {"category": "other", "content": "x" * 2000, "contact": "\n　", "appVersion": "\t"})
    assert response.status_code == 201
    assert response.json()["data"]["contact"] is None
    assert response.json()["data"]["appVersion"] is None
    assert response.json()["data"]["reply"] is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("changes", [
    {"category": "invalid"}, {"content": "  \t　\n"}, {"content": "x" * 2001},
    {"contact": "x" * 201}, {"appVersion": "x" * 65}, {"content": None},
    {"userId": 999}, {"channel": "wxapp"}, {"reply": {"content": "伪造"}},
    {"repliedBy": 999}, {"createdAt": "2026-11-30 00:00:00"}, {"screenshots": []},
    {"isStaff": True}, {"status": "resolved"}, {"app_version": "1.2"},
])
def test_invalid_body_and_forged_ownership_are_rejected(actors, changes):
    """多余字段或非法输入返回安全422，不写入记录且不回显正文。"""
    *_, tokens = actors
    response = _request(Client(), "post", "/api/v1/android-cn/feedbacks", tokens["android"], {"category": "suggestion", "content": "敏感内容不回显", **changes})
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"
    assert response.json()["data"] is None
    assert "敏感内容不回显" not in response.content.decode()
    assert not Feedback.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_authentication_and_user_channel_isolation(actors):
    """无认证401、错令牌渠道403，他人及本人其他提交渠道统一404。"""
    user, other, _, tokens = actors
    feedback = create_feedback(user_id=user.pk, channel="android-cn", category="other", content="用户秘密")
    create_feedback(user_id=other.pk, channel="android-cn", category="other", content="他人秘密")
    create_feedback(user_id=user.pk, channel="wxapp", category="other", content="其他渠道秘密")
    client = Client()
    requests = [
        (f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}", None, 401, "INVALID_TOKEN"),
        (f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}", tokens["other"], 404, "NOT_FOUND"),
        (f"/api/v1/wxapp/feedbacks/{feedback.feedback_id}", tokens["wxapp"], 404, "NOT_FOUND"),
        (f"/api/v1/wxapp/feedbacks/{feedback.feedback_id}", tokens["android"], 403, "CHANNEL_FORBIDDEN"),
    ]
    for path, token, status, code in requests:
        response = _request(client, "get", path, token)
        assert response.status_code == status
        assert response.json()["code"] == code and response.json()["data"] is None
        assert "秘密" not in response.content.decode()
    listed = _request(client, "get", "/api/v1/android-cn/feedbacks", tokens["android"])
    assert listed.json()["data"]["total"] == 1
    assert [item["feedbackId"] for item in listed.json()["data"]["items"]] == [feedback.feedback_id]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("query", ["offset=-1", "limit=0", "limit=101", "offset=abc", "limit=1.2"])
def test_invalid_pagination_is_422(actors, query):
    """分页边界和类型错误不返回任何反馈。"""
    *_, tokens = actors
    response = _request(Client(), "get", f"/api/v1/android-cn/feedbacks?{query}", tokens["android"])
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("feedback_id", ["0", "-1", "abc"])
def test_feedback_id_requires_positive_integer(actors, feedback_id):
    """反馈标识必须是正整数而不是宽松路径字符串。"""
    *_, tokens = actors
    response = _request(Client(), "get", f"/api/v1/android-cn/feedbacks/{feedback_id}", tokens["android"])
    assert response.status_code == 422


@pytest.mark.django_db(transaction=True)
def test_feedback_and_replies_have_no_mutation_or_chat_routes(actors):
    """不存在编辑、删除反馈及普通回复入口，不改变已保存数据。"""
    user, _, _, tokens = actors
    feedback = create_feedback(user_id=user.pk, channel="android-cn", category="other", content="原文")
    client = Client()
    for method, path in (
        ("patch", f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}"),
        ("delete", f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}"),
        ("post", f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}/reply"),
        ("post", f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}/messages"),
    ):
        response = _request(client, method, path, tokens["android"], {"content": "追加"})
        assert response.status_code in (404, 405)
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.content == "原文" and stored.reply_content is None


@pytest.mark.django_db(transaction=True)
def test_unknown_create_failure_is_safe_and_rolls_back(actors, monkeypatch):
    """提交落库后发生未知故障时回滚记录且不泄露正文与底层异常。"""
    from django.db import IntegrityError
    from health_service.infrastructure.persistence import feedbacks as persistence

    *_, tokens = actors
    original = persistence.create_feedback

    def fail_after_create(**kwargs):
        """模拟创建后的数据库故障，验证应用事务和安全异常包装。"""
        original(**kwargs)
        raise IntegrityError("private SQL contact@example.test /private/storage")

    monkeypatch.setattr(persistence, "create_feedback", fail_after_create)
    response = _request(
        Client(),
        "post",
        "/api/v1/android-cn/feedbacks",
        tokens["android"],
        {"category": "problem", "content": "私密反馈原文", "contact": "个人联系方式"},
    )
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert response.json()["data"] is None
    for secret in ("private", "SQL", "contact@example.test", "私密反馈原文", "个人联系方式"):
        assert secret not in response.content.decode()
    assert not Feedback.objects.exists()
