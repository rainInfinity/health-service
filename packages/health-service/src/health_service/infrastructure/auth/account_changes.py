"""通过 Redis 原子预算限制本人改密和改名的当前密码校验尝试。"""

from django.conf import settings
from redis import Redis

# 首次取得额度时启动固定窗口；递增与设置过期在同一 Redis 操作内完成。
_CLAIM_ATTEMPT = """
local current = redis.call('GET', KEYS[1])
if current and tonumber(current) >= tonumber(ARGV[1]) then
    return 0
end
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 1
"""


class AccountChangeRateLimited(Exception):
    """表示同一用户当前窗口的凭据修改尝试额度已经耗尽。"""


def claim_account_change_attempt(user_id: int) -> None:
    """在验证当前密码前取得共享额度，Redis 故障直接向上报告。"""
    with Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2) as client:
        allowed = client.eval(
            _CLAIM_ATTEMPT,
            1,
            f"health:account-change:{settings.DATABASES['default']['NAME']}:{user_id}",
            settings.ACCOUNT_CHANGE_ATTEMPT_LIMIT,
            settings.ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS,
        )
    if not allowed:
        raise AccountChangeRateLimited
