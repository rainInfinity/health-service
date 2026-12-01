"""为账号维护回归提供独立用户及仅清理本人 Redis 预算的夹具。"""

from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from health_service.application.accounts import register_user
from redis import Redis

PASSWORD = "Violet-forest-549!strong"  # 测试账号初始密码，不用于既有本机账号。
NEW_PASSWORD = "Copper-orchid-738!strong"  # 修改后用于重登的独立有效密码。


def budget_key(user_id: int) -> str:
    """定位当前隔离数据库中某个测试用户的共享尝试预算。"""
    return f"health:account-change:{settings.DATABASES['default']['NAME']}:{user_id}"


@pytest.fixture
def account_user():
    """创建带资料和管理权限的隔离用户，清理时不触碰其他账号额度。"""
    account = register_user(username=f"settings-{uuid4().hex}", password=PASSWORD, channel="android-cn")
    user = get_user_model().objects.get(pk=account.user_id)
    user.is_staff = True
    user.save(update_fields={"is_staff"})
    with Redis.from_url(settings.REDIS_URL) as client:
        client.delete(budget_key(user.pk))
    try:
        yield user
    finally:
        with Redis.from_url(settings.REDIS_URL) as client:
            client.delete(budget_key(user.pk))
