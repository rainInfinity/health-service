"""验证账号操作额度耗尽及 Redis 故障不会被静默放行。"""

from unittest.mock import MagicMock, patch

import pytest
from health_service.infrastructure.auth.account_changes import (
    AccountChangeRateLimited,
    claim_account_change_attempt,
)
from redis.exceptions import ConnectionError


def test_exhausted_attempt_budget_is_rejected():
    """预算服务拒绝额度时，用例必须收到限流错误。"""
    client = MagicMock()
    client.__enter__.return_value.eval.return_value = 0
    with patch("health_service.infrastructure.auth.account_changes.Redis.from_url", return_value=client):
        with pytest.raises(AccountChangeRateLimited):
            claim_account_change_attempt(42)


def test_redis_failure_cannot_authorize_password_check():
    """基础设施故障必须向上报告，不得当作仍有额度。"""
    with patch(
        "health_service.infrastructure.auth.account_changes.Redis.from_url",
        side_effect=ConnectionError("sensitive redis address"),
    ):
        with pytest.raises(ConnectionError):
            claim_account_change_attempt(42)
