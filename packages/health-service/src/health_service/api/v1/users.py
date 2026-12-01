"""实现普通渠道已登录用户的本人账号与资料查询。"""

from asgiref.sync import sync_to_async
from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent
from django.http import FileResponse, HttpRequest
from django.http.multipartparser import MultiPartParser, MultiPartParserError
from ninja import Router

from health_service.api.exceptions import ApiError, ApiErrorCode
from health_service.api.responses import ApiResponse, success_response
from health_service.application.accounts import (
    UsernameAlreadyExists,
    change_password,
    change_username,
)
from health_service.application.avatar_exceptions import AvatarInputInvalid
from health_service.application.avatars import delete_avatar, open_avatar, upload_avatar
from health_service.application.exceptions import InvalidCredentials
from health_service.application.profiles import read_profile, update_profile
from health_service.infrastructure.auth.access import ChannelAccessAuth
from health_service.schemas.requests.accounts import PasswordChangeRequest, UsernameChangeRequest
from health_service.schemas.requests.profiles import ProfilePatchRequest
from health_service.schemas.responses.accounts import MyAccountResponse, UserPublicResponse
from health_service.schemas.responses.avatars import AvatarUploadResponse
from health_service.schemas.responses.profiles import (
    MyProfileResponse,
    to_my_profile_response,
)

from .common import require_authenticated_channel
from .contracts import ERROR_RESPONSES

router = Router(tags=["用户端用户与资料"])




@router.get(
    "/{channel}/users/me",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[MyAccountResponse], **ERROR_RESPONSES},
    by_alias=True,
)
async def read_my_account(request: HttpRequest, channel: str):
    """返回当前渠道已认证用户的公开账号字段。"""
    require_authenticated_channel(request, channel)
    user = request.user
    return success_response(
        request,
        MyAccountResponse(
            user_id=user.pk,
            username=user.username,
            avatar_url=f"/api/v1/{channel}/users/me/avatar" if user.avatar_storage_key else None,
        ),
    )


@router.get(
    "/{channel}/users/me/profile",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[MyProfileResponse], **ERROR_RESPONSES},
    by_alias=True,
)
async def read_my_profile(request: HttpRequest, channel: str):
    """返回本人健康资料；不存在时仅投影未填写值。"""
    require_authenticated_channel(request, channel)
    profile = await sync_to_async(read_profile, thread_sensitive=True)(request.user.pk)
    return success_response(request, to_my_profile_response(profile))


@router.patch(
    "/{channel}/users/me/profile",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[MyProfileResponse], **ERROR_RESPONSES},
    by_alias=True,
)
async def update_my_profile(request: HttpRequest, channel: str, body: ProfilePatchRequest):
    """只应用请求实际提交的本人资料字段。"""
    require_authenticated_channel(request, channel)
    changes = body.model_dump(exclude_unset=True)
    if "history_json" in body.model_fields_set and body.history_json is not None:
        changes["history_json"] = body.history_json.model_dump(
            exclude_unset=True,
            by_alias=False,
        )
    profile = await sync_to_async(update_profile, thread_sensitive=True)(
        request.user.pk,
        changes,
    )
    return success_response(request, to_my_profile_response(profile))


@router.post(
    "/{channel}/users/me/password",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[None], **ERROR_RESPONSES},
    by_alias=True,
)
async def update_my_password(request: HttpRequest, channel: str, body: PasswordChangeRequest):
    """修改本人密码，成功后由客户端清除旧登录态。"""
    require_authenticated_channel(request, channel)
    try:
        await sync_to_async(change_password, thread_sensitive=True)(
            user_id=request.user.pk,
            auth_version=request.auth_version,
            current_password=body.current_password,
            new_password=body.new_password,
        )
    except InvalidCredentials as error:
        raise ApiError(ApiErrorCode.INVALID_CREDENTIALS) from error
    return success_response(request, None)


@router.patch(
    "/{channel}/users/me/username",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[UserPublicResponse], **ERROR_RESPONSES},
    by_alias=True,
)
async def update_my_username(request: HttpRequest, channel: str, body: UsernameChangeRequest):
    """修改本人登录用户名，仅实际改名时撤销全部旧登录。"""
    require_authenticated_channel(request, channel)
    try:
        account = await sync_to_async(change_username, thread_sensitive=True)(
            user_id=request.user.pk,
            auth_version=request.auth_version,
            current_password=body.current_password,
            username=body.username,
        )
    except InvalidCredentials as error:
        raise ApiError(ApiErrorCode.INVALID_CREDENTIALS) from error
    except UsernameAlreadyExists as error:
        raise ApiError(ApiErrorCode.USERNAME_EXISTS) from error
    return success_response(
        request, UserPublicResponse(user_id=account.user_id, username=account.username)
    )


def _store_avatar_upload(request: HttpRequest) -> None:
    """在同步线程解析 PUT multipart，只接受单个 file 并关闭所有临时上传。"""
    if request.content_type != "multipart/form-data":
        raise AvatarInputInvalid
    try:
        fields, files = MultiPartParser(
            request.META, request, request.upload_handlers, request.encoding
        ).parse()
    except (MultiPartParserError, RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent) as error:
        raise AvatarInputInvalid from error
    try:
        if fields or set(files) != {"file"} or len(files.getlist("file")) != 1:
            raise AvatarInputInvalid
        upload_avatar(
            user_id=request.user.pk,
            auth_version=request.auth_version,
            upload=files["file"],
        )
    finally:
        for _, uploads in files.lists():
            for upload in uploads:
                upload.close()


@router.put(
    "/{channel}/users/me/avatar",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[AvatarUploadResponse], **ERROR_RESPONSES},
    by_alias=True,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "additionalProperties": False,
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def replace_my_avatar(request: HttpRequest, channel: str):
    """替换跨渠道共用的本人私有头像，不把客户端文件名用于存储。"""
    require_authenticated_channel(request, channel)
    await sync_to_async(_store_avatar_upload, thread_sensitive=True)(request)
    return success_response(
        request, AvatarUploadResponse(avatar_url=f"/api/v1/{channel}/users/me/avatar")
    )


def _avatar_file_response(user_id: int) -> FileResponse:
    """在线程内打开受保护头像并设置私有、不缓存的图片响应。"""
    response = FileResponse(open_avatar(user_id=user_id), content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@router.get(
    "/{channel}/users/me/avatar",
    auth=ChannelAccessAuth(),
    response={200: None, **ERROR_RESPONSES},
)
async def read_my_avatar(request: HttpRequest, channel: str):
    """鉴权后读取本人当前头像，成功返回 JPEG 而不是 JSON。"""
    require_authenticated_channel(request, channel)
    return await sync_to_async(_avatar_file_response, thread_sensitive=True)(request.user.pk)


@router.delete(
    "/{channel}/users/me/avatar",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[None], **ERROR_RESPONSES},
    by_alias=True,
)
async def remove_my_avatar(request: HttpRequest, channel: str):
    """幂等移除本人头像，引用提交后再清理旧文件。"""
    require_authenticated_channel(request, channel)
    await sync_to_async(delete_avatar, thread_sensitive=True)(
        user_id=request.user.pk, auth_version=request.auth_version
    )
    return success_response(request, None)
