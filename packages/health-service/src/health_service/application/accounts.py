"""编排账号注册与认证业务用例。"""

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from health_service.domain.channels import ChannelLabel
from health_service.infrastructure.auth.account_changes import claim_account_change_attempt
from health_service.infrastructure.auth.tokens import (
    InvalidRefreshTokenError,
    IssuedTokenPair,
    RefreshChannelMismatchError,
    issue_token_pair,
    revoke_refresh_token,
    rotate_refresh_token,
)
from health_service.infrastructure.auth.versions import require_account_version
from health_service.infrastructure.persistence.accounts import create_account, save_account_username
from health_service.infrastructure.persistence.exceptions import UsernameConflictError
from health_service.infrastructure.persistence.profiles import create_profile
from health_service.schemas.internal import AccountSummary

from .exceptions import (
    InvalidCredentials,
    InvalidRefreshToken,
    RefreshChannelMismatch,
)


class UsernameAlreadyExists(Exception):
    """表示注册用户名已被其他账号占用。"""


def register_user(*, username: str, password: str, channel: str) -> AccountSummary:
    """校验注册信息，并在同一事务内创建账号、来源渠道及空资料。"""
    user_model = get_user_model()
    normalized_username = user_model.normalize_username(username)
    username_field = user_model._meta.get_field("username")
    username_field.run_validators(normalized_username)
    candidate = user_model(username=normalized_username)
    validate_password(password, user=candidate)

    try:
        with transaction.atomic():
            account = create_account(
                username=normalized_username,
                password=password,
                registration_channel=channel,
            )
            create_profile(user_id=account.user_id)
    except UsernameConflictError as error:
        raise UsernameAlreadyExists from error

    return account


def login_user(*, username: str, password: str, channel: str) -> IssuedTokenPair:
    """验证账号可用状态及管理权限，并签发绑定当前渠道的令牌对。"""
    user_model = get_user_model()
    normalized_username = user_model.normalize_username(username)
    with transaction.atomic():
        try:
            user = user_model.objects.select_for_update().get(username=normalized_username)
        except user_model.DoesNotExist as error:
            # 与错误密码保留相近的哈希成本，不泄露账号是否存在。
            user_model().set_password(password)
            raise InvalidCredentials from error
        if (
            user.username != normalized_username
            or not user.check_password(password)
            or not user.is_active
            or user.deleted_at is not None
            or (channel == ChannelLabel.MANAGER.value and not user.is_staff)
        ):
            raise InvalidCredentials
        return issue_token_pair(user, channel)


def refresh_user_tokens(*, raw_token: str, channel: str) -> IssuedTokenPair:
    """将令牌适配层错误转换为稳定的账号用例异常。"""
    try:
        return rotate_refresh_token(raw_token, channel)
    except InvalidRefreshTokenError as error:
        raise InvalidRefreshToken from error
    except RefreshChannelMismatchError as error:
        raise RefreshChannelMismatch from error


def logout_user(*, raw_token: str, channel: str) -> None:
    """将令牌适配层登出错误转换为稳定的账号用例异常。"""
    try:
        revoke_refresh_token(raw_token, channel)
    except InvalidRefreshTokenError as error:
        raise InvalidRefreshToken from error
    except RefreshChannelMismatchError as error:
        raise RefreshChannelMismatch from error


def change_password(
    *, user_id: int, auth_version: int, current_password: str, new_password: str
) -> None:
    """锁内验证当前凭据，原子保存新密码并撤销此前全部登录。"""
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=user_id)
        require_account_version(user, auth_version)
        claim_account_change_attempt(user_id)
        if not user.check_password(current_password):
            raise InvalidCredentials
        if current_password == new_password:
            raise ValidationError("新密码不能与当前密码相同")
        validate_password(new_password, user=user)
        user.set_password(new_password)
        user.auth_version += 1
        user.save(update_fields={"password", "auth_version"})


def change_username(
    *, user_id: int, auth_version: int, current_password: str, username: str
) -> AccountSummary:
    """沿用注册规则修改用户名、释放旧名，并原子撤销旧登录。"""
    user_model = get_user_model()
    normalized = user_model.normalize_username(username)
    user_model._meta.get_field("username").run_validators(normalized)
    try:
        with transaction.atomic():
            user = user_model.objects.select_for_update().get(pk=user_id)
            require_account_version(user, auth_version)
            claim_account_change_attempt(user_id)
            if not user.check_password(current_password):
                raise InvalidCredentials
            if normalized == user.username:
                return AccountSummary(user_id=user.pk, username=user.username)
            user.auth_version += 1
            return save_account_username(user, normalized)
    except UsernameConflictError as error:
        raise UsernameAlreadyExists from error
