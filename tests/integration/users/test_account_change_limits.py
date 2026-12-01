"""用隔离用户的真实 Redis 预算验证固定窗口、原子额度与用户隔离。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from health_service.infrastructure.auth.account_changes import (
    AccountChangeRateLimited,
    claim_account_change_attempt,
)
from redis import Redis

from tests.integration.account_settings_support import budget_key

pytestmark = pytest.mark.django_db(transaction=True)
pytest_plugins = ["tests.integration.account_settings_support"]


def test_last_attempt_is_atomic_and_expiry_restores_budget(account_user, settings):
    """并发只能取得一个最后额度，过期后重开窗口且不改变其他用户预算。"""
    settings.ACCOUNT_CHANGE_ATTEMPT_LIMIT = 2
    settings.ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS = 300
    claim_account_change_attempt(account_user.pk)
    barrier = Barrier(2)

    def attempt():
        """在同一窗口同时竞争最后一个可用额度。"""
        barrier.wait(timeout=5)
        try:
            claim_account_change_attempt(account_user.pk)
        except AccountChangeRateLimited:
            return "limited"
        return "allowed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(outcomes) == ["allowed", "limited"]
    other_id = -account_user.pk
    with Redis.from_url(settings.REDIS_URL) as client:
        try:
            claim_account_change_attempt(other_id)
            assert client.get(budget_key(other_id)) == b"1"
            key = budget_key(account_user.pk)
            assert 0 < client.ttl(key) <= 300
            # 由 Redis 自身使窗口过期，不等待真实五分钟或替换 Lua 实现。
            client.pexpireat(key, 1)
            claim_account_change_attempt(account_user.pk)
            assert client.get(key) == b"1"
            assert client.get(budget_key(other_id)) == b"1"
        finally:
            client.delete(budget_key(other_id))
