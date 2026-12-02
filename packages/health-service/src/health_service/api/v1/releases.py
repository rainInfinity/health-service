"""提供受管理渠道保护的官网静态部署、Android 归档发布及发布历史查询路由。"""

from asgiref.sync import sync_to_async
from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent
from django.http import HttpRequest
from django.http.multipartparser import MultiPartParser, MultiPartParserError
from ninja import Query, Router

from health_service.api.responses import ApiResponse, success_response
from health_service.application import releases as release_use_cases
from health_service.application.release_exceptions import ReleaseInputInvalid
from health_service.infrastructure.auth.access import ChannelAccessAuth
from health_service.schemas.internal.releases import (
    AndroidReleaseData,
    WebsiteDeploymentData,
)
from health_service.schemas.requests.releases import AndroidReleasePageRequest
from health_service.schemas.responses.releases import (
    AndroidReleasePageResponse,
    AndroidReleaseResponse,
    WebsiteDeploymentResponse,
    to_android_release_page_response,
    to_android_release_response,
    to_website_deployment_response,
)

from .common import require_manager_channel
from .contracts import ERROR_RESPONSES

router = Router(tags=["管理端发布"])

_ANDROID_REQUIRED_FIELDS = frozenset({"version", "versionCode", "sha256", "packageId"})
_ANDROID_ALLOWED_FIELDS = _ANDROID_REQUIRED_FIELDS | {"notes"}
_ANDROID_LIST_ALLOWED_QUERY = frozenset({"offset", "limit"})


def _parse_strict_multipart(request: HttpRequest):
    """解析 multipart/form-data 请求，拒绝非 multipart 或协议级超限输入。"""
    if request.content_type != "multipart/form-data":
        raise ReleaseInputInvalid("请求必须使用 multipart/form-data")
    try:
        return MultiPartParser(
            request.META,
            request,
            request.upload_handlers,
            request.encoding,
        ).parse()
    except (MultiPartParserError, RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent) as error:
        raise ReleaseInputInvalid("multipart 请求格式非法") from error


def _deploy_website_from_request(request: HttpRequest) -> WebsiteDeploymentData:
    """在同步线程内严格校验官网部署表单并执行安全解压与原子切换。"""
    fields, files = _parse_strict_multipart(request)
    try:
        if fields or set(files) != {"file"} or len(files.getlist("file")) != 1:
            raise ReleaseInputInvalid("仅接受单个必填 file 字段")
        upload = files["file"]
        return release_use_cases.deploy_website(
            publisher_id=request.user.pk,
            upload=upload,
            filename=upload.name or "",
        )
    finally:
        for _, uploads in files.lists():
            for upload in uploads:
                upload.close()


def _publish_android_from_request(request: HttpRequest) -> AndroidReleaseData:
    """在同步线程内严格校验 Android 发布表单，拒绝未知或重复字段并执行原子发布。"""
    fields, files = _parse_strict_multipart(request)
    try:
        if set(files) != {"file"} or len(files.getlist("file")) != 1:
            raise ReleaseInputInvalid("仅接受单个必填 file 字段")
        field_keys = set(fields)
        if not (_ANDROID_REQUIRED_FIELDS <= field_keys <= _ANDROID_ALLOWED_FIELDS):
            raise ReleaseInputInvalid("存在缺失或未声明的表单字段")
        for key in field_keys:
            if len(fields.getlist(key)) != 1:
                raise ReleaseInputInvalid("禁止重复提交同一表单字段")
        upload = files["file"]
        notes_raw = fields.get("notes")
        return release_use_cases.publish_android_release(
            publisher_id=request.user.pk,
            upload=upload,
            filename=upload.name or "",
            version=fields["version"],
            version_code_raw=fields["versionCode"],
            sha256=fields["sha256"],
            package_id_raw=fields["packageId"],
            notes_raw=notes_raw,
        )
    finally:
        for _, uploads in files.lists():
            for upload in uploads:
                upload.close()


@router.post(
    "/manager/website/deploy",
    auth=ChannelAccessAuth(),
    response={201: ApiResponse[WebsiteDeploymentResponse], **ERROR_RESPONSES},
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
                        "properties": {
                            "file": {
                                "type": "string",
                                "format": "binary",
                                "description": "官网静态构建产物 .zip 压缩包",
                            }
                        },
                    }
                }
            },
        }
    },
)
async def deploy_website(request: HttpRequest):
    """逐请求核验管理权限后部署官网静态构建包并原子切换线上版本。"""
    require_manager_channel(request, "manager")
    deployment = await sync_to_async(_deploy_website_from_request, thread_sensitive=True)(request)
    return success_response(request, to_website_deployment_response(deployment), status=201)


@router.post(
    "/manager/releases/android",
    auth=ChannelAccessAuth(),
    response={201: ApiResponse[AndroidReleaseResponse], **ERROR_RESPONSES},
    by_alias=True,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file", "version", "versionCode", "sha256", "packageId"],
                        "additionalProperties": False,
                        "properties": {
                            "file": {
                                "type": "string",
                                "format": "binary",
                                "description": "Android 原生归档 .apk 安装包",
                            },
                            "version": {
                                "type": "string",
                                "pattern": "^[0-9A-Za-z._-]{1,32}$",
                                "description": "语义版本号，全局唯一",
                            },
                            "versionCode": {
                                "type": "string",
                                "pattern": "^[1-9][0-9]*$",
                                "description": "32 位正整数版本码，全局唯一且严格递增",
                            },
                            "sha256": {
                                "type": "string",
                                "pattern": "^[0-9a-f]{64}$",
                                "description": "APK 文件 64 位小写 SHA-256 摘要",
                            },
                            "packageId": {
                                "type": "string",
                                "pattern": "^[1-9][0-9]*$",
                                "description": "Pushy 原生基准 packageId",
                            },
                            "notes": {
                                "type": "string",
                                "maxLength": 10000,
                                "description": "可选多行更新日志，按行拆分去空白并忽略空行",
                            },
                        },
                    }
                }
            },
        }
    },
)
async def publish_android_release(request: HttpRequest):
    """逐请求核验管理权限后发布 Android 归档 APK 并原子更新公开 latest.json。"""
    require_manager_channel(request, "manager")
    release = await sync_to_async(_publish_android_from_request, thread_sensitive=True)(request)
    return success_response(request, to_android_release_response(release), status=201)


@router.get(
    "/manager/releases/android",
    auth=ChannelAccessAuth(),
    response={200: ApiResponse[AndroidReleasePageResponse], **ERROR_RESPONSES},
    by_alias=True,
)
async def list_android_releases(
    request: HttpRequest,
    query: Query[AndroidReleasePageRequest],
):
    """逐请求核验管理权限后按 id 倒序分页查询 Android 发布历史。"""
    require_manager_channel(request, "manager")
    if set(request.GET) - _ANDROID_LIST_ALLOWED_QUERY:
        raise ReleaseInputInvalid("存在未声明的查询参数")
    if any(len(request.GET.getlist(key)) != 1 for key in request.GET):
        raise ReleaseInputInvalid("禁止重复查询参数")
    page = await sync_to_async(release_use_cases.list_android_releases, thread_sensitive=True)(
        offset=query.offset,
        limit=query.limit,
    )
    return success_response(request, to_android_release_page_response(page))
