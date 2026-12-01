"""统一验证账号当前认证版本，拒绝旧格式或旧凭据令牌。"""

from ninja_jwt.exceptions import InvalidToken


def require_account_version(user, version: object) -> None:
    """仅允许可用账号使用严格非负整数且匹配当前版本的令牌。"""
    if (
        type(version) is not int
        or version < 0
        or version != user.auth_version
        or not user.is_active
        or user.deleted_at is not None
    ):
        raise InvalidToken()
