"""使用真实数据库验证反馈归属、类别和回复成组约束。"""

from itertools import product

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from health_service.models import Channel, Feedback


@pytest.fixture
def owners():
    """建立提交者、回复人员和普通来源渠道。"""
    user = get_user_model().objects.create_user(username="feedback-model-user")
    manager = get_user_model().objects.create_user(username="feedback-model-manager", is_staff=True)
    channel = Channel.objects.create(label="android-cn")
    return user, manager, channel


@pytest.mark.django_db
def test_feedback_persists_audit_and_protects_ownership(owners):
    """合法反馈持久化且不能删除被引用的账号及渠道。"""
    user, manager, channel = owners
    feedback = Feedback.objects.create(user=user, channel=channel, category="problem", content="问题")
    feedback.refresh_from_db()
    assert feedback.reply_content is feedback.replied_by_id is feedback.replied_at is None
    assert feedback.created_at == feedback.updated_at
    for owner in (user, channel):
        with pytest.raises(ProtectedError):
            owner.delete()
    feedback.reply_content = "官方答复"
    feedback.replied_by = manager
    feedback.replied_at = timezone.now()
    feedback.save(update_fields={"reply_content", "replied_by", "replied_at"})
    feedback.refresh_from_db()
    assert feedback.reply_content == "官方答复"
    with pytest.raises(ProtectedError):
        manager.delete()
    assert {tuple(index.fields) for index in Feedback._meta.indexes} >= {
        ("user", "channel", "-created_at", "-id"), ("-created_at", "-id"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("category", ["invalid", "", "Problem"])
def test_database_rejects_unknown_category(owners, category):
    """绕过应用校验直接插入仍不能保存非法类别。"""
    user, _, channel = owners
    with pytest.raises(IntegrityError), transaction.atomic():
        Feedback.objects.create(user=user, channel=channel, category=category, content="正文")
    assert not Feedback.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("present", [flags for flags in product([False, True], repeat=3) if 0 < sum(flags) < 3])
def test_database_rejects_every_partial_reply(owners, present):
    """三个回复字段任意部分组合均被真实检查约束拒绝。"""
    user, manager, channel = owners
    fields = dict(zip(("reply_content", "replied_by_id", "replied_at"), ("回复", manager.pk, timezone.now()), strict=True))
    values = {field: value if enabled else None for (field, value), enabled in zip(fields.items(), present, strict=True)}
    with pytest.raises(IntegrityError), transaction.atomic():
        Feedback.objects.create(user=user, channel=channel, category="other", content="正文", **values)
    assert not Feedback.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("content", ["", " ", "\t\n\r", "　"])
def test_database_rejects_empty_or_whitespace_reply(owners, content):
    """即使回复人和时间完整，空白正文也不能绕过数据库约束。"""
    user, manager, channel = owners
    with pytest.raises(IntegrityError), transaction.atomic():
        Feedback.objects.create(user=user, channel=channel, category="suggestion", content="正文", reply_content=content, replied_by=manager, replied_at=timezone.now())
