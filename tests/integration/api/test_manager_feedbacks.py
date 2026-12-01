"""验证当前管理权限下的反馈查询和一次性官方回复 HTTP 行为。"""

import json

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client
from health_service.application.feedbacks import create_feedback
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import Feedback


@pytest.fixture
def actors():
    """建立两名提交者与当前有管理权限的账号及有效渠道令牌。"""
    users = get_user_model()
    user = users.objects.create_user(username="manager-feedback-user")
    other = users.objects.create_user(username="manager-feedback-other")
    manager = users.objects.create_user(username="manager-feedback-staff", is_staff=True)
    feedback = create_feedback(user_id=user.pk, channel="android-cn", category="problem", content="用户正文")
    second = create_feedback(user_id=other.pk, channel="wxapp", category="suggestion", content="另一用户正文")
    return user, other, manager, feedback, second, {
        "manager": issue_token_pair(manager, "manager").access_token,
        "staff_ordinary": issue_token_pair(manager, "android-cn").access_token,
        "ordinary": issue_token_pair(user, "android-cn").access_token,
        "forged_manager": issue_token_pair(user, "manager").access_token,
    }


def _request(client, method, path, token=None, payload=None):
    """以有效签名令牌发送 JSON 管理请求。"""
    headers = {} if token is None else {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    if payload is None:
        return getattr(client, method)(path, **headers)
    return getattr(client, method)(path, data=json.dumps(payload), content_type="application/json", **headers)


@pytest.mark.django_db(transaction=True)
def test_manager_lists_across_users_and_filters_only_ordinary_sources(actors):
    """管理分页包含提交者标识，来源过滤和计数一致且详情可跨用户。"""
    user, other, _, feedback, second, tokens = actors
    client = Client()
    response = _request(client, "get", "/api/v1/manager/feedbacks", tokens["manager"])
    assert response.status_code == 200
    page = response.json()["data"]
    assert page["total"] == 2 and page["offset"] == 0 and page["limit"] == 20
    assert {item["userId"] for item in page["items"]} == {user.pk, other.pk}
    assert [item["feedbackId"] for item in page["items"]] == [second.feedback_id, feedback.feedback_id]
    filtered = _request(client, "get", "/api/v1/manager/feedbacks?channel=android-cn&offset=0&limit=1", tokens["manager"])
    assert filtered.status_code == 200
    assert filtered.json()["data"]["total"] == 1
    assert filtered.json()["data"]["items"][0]["feedbackId"] == feedback.feedback_id
    detail = _request(client, "get", f"/api/v1/manager/feedbacks/{second.feedback_id}", tokens["manager"])
    assert detail.status_code == 200
    assert detail.json()["data"]["userId"] == other.pk
    assert detail.json()["data"]["reply"] is None
    empty = _request(client, "get", "/api/v1/manager/feedbacks?channel=ios-cn", tokens["manager"])
    assert empty.json()["data"]["total"] == 0 and empty.json()["data"]["items"] == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("query", ["channel=manager", "channel=unknown", "channel=", "offset=-1", "limit=0", "limit=101"])
def test_invalid_manager_filter_and_pagination_are_422(actors, query):
    """非法来源不能静默退化为跨全部渠道查询。"""
    *_, tokens = actors
    response = _request(Client(), "get", f"/api/v1/manager/feedbacks?{query}", tokens["manager"])
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT" and response.json()["data"] is None


@pytest.mark.django_db(transaction=True)
def test_manager_routes_require_manager_channel_and_current_staff(actors):
    """普通令牌、普通账号伪造渠道和撤权管理账号都无法查询或回复。"""
    _, _, manager, feedback, _, tokens = actors
    client = Client()
    paths = (
        ("get", "/api/v1/manager/feedbacks", None),
        ("get", f"/api/v1/manager/feedbacks/{feedback.feedback_id}", None),
        ("post", f"/api/v1/manager/feedbacks/{feedback.feedback_id}/reply", {"content": "不应成功"}),
    )
    for token in (tokens["ordinary"], tokens["staff_ordinary"], tokens["forged_manager"]):
        for method, path, payload in paths:
            response = _request(client, method, path, token, payload)
            assert response.status_code == 403
            assert response.json()["code"] == "CHANNEL_FORBIDDEN"
            assert response.json()["data"] is None
    for method, path, payload in paths:
        response = _request(client, method, path, None, payload)
        assert response.status_code == 401
    valid = _request(client, "get", "/api/v1/manager/feedbacks", tokens["manager"])
    assert valid.status_code == 200
    manager.is_staff = False
    manager.save(update_fields={"is_staff"})
    for method, path, payload in paths:
        response = _request(client, method, path, tokens["manager"], payload)
        assert response.status_code == 403
        assert response.json()["data"] is None
    assert Feedback.objects.get(pk=feedback.feedback_id).reply_content is None
    manager.is_staff = True
    manager.is_active = False
    manager.save(update_fields={"is_staff", "is_active"})
    for method, path, payload in paths:
        response = _request(client, method, path, tokens["manager"], payload)
        assert response.status_code == 401
        assert response.json()["code"] == "INVALID_TOKEN"


@pytest.mark.django_db(transaction=True)
def test_reply_returns_201_then_409_and_never_exposes_operator(actors):
    """同文或异文重发都冲突，原回复保持不变，普通读取仅有单条公开回复。"""
    user, _, manager, feedback, _, tokens = actors
    client = Client()
    path = f"/api/v1/manager/feedbacks/{feedback.feedback_id}/reply"
    created = _request(client, "post", path, tokens["manager"], {"content": "  官方答复\n"})
    assert created.status_code == 201
    reply = created.json()["data"]
    assert set(reply) == {"content", "repliedAt"} and reply["content"] == "官方答复"
    assert len(reply["repliedAt"]) == 19
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    original_time = stored.replied_at
    assert stored.replied_by_id == manager.pk
    for content in ("官方答复", "新答复"):
        repeated = _request(client, "post", path, tokens["manager"], {"content": content})
        assert repeated.status_code == 409
        assert repeated.json()["code"] == "CONFLICT"
    stored.refresh_from_db()
    assert stored.reply_content == "官方答复" and stored.replied_at == original_time
    public = _request(client, "get", f"/api/v1/android-cn/feedbacks/{feedback.feedback_id}", tokens["ordinary"])
    assert public.json()["data"]["reply"] == reply
    assert "userId" not in public.json()["data"]
    assert "status" not in public.json()["data"]
    assert "repliedBy" not in public.content.decode()
    listed = _request(client, "get", "/api/v1/android-cn/feedbacks", tokens["ordinary"])
    assert listed.json()["data"]["items"][0]["reply"] == reply
    detail = _request(client, "get", f"/api/v1/manager/feedbacks/{feedback.feedback_id}", tokens["manager"])
    assert detail.json()["data"]["userId"] == user.pk
    assert detail.json()["data"]["reply"] == reply
    for method in ("patch", "put", "delete"):
        response = _request(client, method, path, tokens["manager"], {"content": "篡改"})
        assert response.status_code in (404, 405)
    stored.refresh_from_db()
    assert stored.reply_content == "官方答复" and stored.replied_at == original_time


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("body", [
    {"content": " "}, {"content": "x" * 2001}, {"content": None},
    {"content": "伪造", "repliedBy": 1}, {"content": "伪造", "repliedAt": "2026-11-30 00:00:00"},
    {"content": "伪造", "userId": 1}, {"content": "伪造", "reply": {}},
])
def test_invalid_reply_does_not_leave_partial_fields(actors, body):
    """回复正文和所有伪造身份、时间字段在保存前被拒绝。"""
    _, _, _, feedback, _, tokens = actors
    response = _request(Client(), "post", f"/api/v1/manager/feedbacks/{feedback.feedback_id}/reply", tokens["manager"], body)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content is stored.replied_by_id is stored.replied_at is None


@pytest.mark.django_db(transaction=True)
def test_missing_feedback_is_404_for_manager_detail_and_reply(actors):
    """资源缺失时查询及回复都返回安全404。"""
    *_, tokens = actors
    client = Client()
    for method, suffix, payload in (("get", "", None), ("post", "/reply", {"content": "回复"})):
        response = _request(client, method, f"/api/v1/manager/feedbacks/999999999{suffix}", tokens["manager"], payload)
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"


@pytest.mark.django_db(transaction=True)
def test_unknown_reply_failure_is_safe_500_and_rolls_back(actors, monkeypatch):
    """底层保存后抛异常仍回滚，安全响应不泄露异常或敏感正文。"""
    from health_service.infrastructure.persistence import feedbacks as persistence

    _, _, _, feedback, _, tokens = actors
    original = persistence.save_reply

    def fail_after_save(**kwargs):
        """模拟成功写入后的基础设施异常以检验事务边界。"""
        original(**kwargs)
        raise IntegrityError("private reply SQL contact@example.test /private/storage")

    monkeypatch.setattr(persistence, "save_reply", fail_after_save)
    response = _request(Client(), "post", f"/api/v1/manager/feedbacks/{feedback.feedback_id}/reply", tokens["manager"], {"content": "机密回复正文"})
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert response.json()["data"] is None
    assert set(response.json()) == {"code", "message", "data", "requestId"}
    for secret in ("private", "SQL", "contact@example.test", "机密回复正文"):
        assert secret not in response.content.decode()
    stored = Feedback.objects.get(pk=feedback.feedback_id)
    assert stored.reply_content is stored.replied_by_id is stored.replied_at is None
