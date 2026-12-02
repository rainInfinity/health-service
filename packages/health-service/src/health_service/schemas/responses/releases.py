"""定义管理端官网部署与 Android 发布响应的白名单投影 Schema。"""

from ninja import Schema
from pydantic import ConfigDict, Field

from health_service.schemas.internal.releases import (
    AndroidReleaseData,
    AndroidReleasePageData,
    WebsiteDeploymentData,
)
from health_service.schemas.responses.types import BeijingDateTime


class ReleasePublisherResponse(Schema):
    """公开管理端可见的发布者信息。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    user_id: int = Field(alias="userId", description="发布者用户主键")
    username: str = Field(description="发布者当前登录用户名")


class WebsiteDeploymentResponse(Schema):
    """公开官网静态构建包部署成功后的审计信息。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    deployment_id: int = Field(alias="deploymentId", description="部署记录主键")
    file_count: int = Field(alias="fileCount", description="本次部署包含的有效静态文件数")
    deployed_at: BeijingDateTime = Field(alias="deployedAt", description="部署时间（北京时间）")
    published_by: ReleasePublisherResponse = Field(alias="publishedBy", description="执行部署的管理账号")


class AndroidReleaseResponse(Schema):
    """公开管理端 Android 归档 APK 发布记录。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    release_id: int = Field(alias="releaseId", description="发布记录主键")
    version: str = Field(description="语义版本号")
    version_code: int = Field(alias="versionCode", description="Android 内部版本码")
    size_bytes: int = Field(alias="sizeBytes", description="APK 实际字节数")
    sha256: str = Field(description="APK 实算 64 位小写 SHA-256")
    package_id: int = Field(alias="packageId", description="Pushy 原生基准 packageId")
    apk_url: str = Field(alias="apkUrl", description="相对官网根路径的公开 APK 下载路径")
    released_at: BeijingDateTime = Field(alias="releasedAt", description="发布时间（北京时间）")
    notes: list[str] = Field(description="规范化后的更新日志行列表")
    published_by: ReleasePublisherResponse = Field(alias="publishedBy", description="执行发布的管理账号")


class AndroidReleasePageResponse(Schema):
    """公开按 releaseId 倒序排列的 Android 发布历史分页。"""

    items: list[AndroidReleaseResponse] = Field(description="当前页发布记录")
    total: int = Field(description="发布记录总数")
    offset: int = Field(description="当前分页偏移量")
    limit: int = Field(description="本页条数上限")


def to_website_deployment_response(
    deployment: WebsiteDeploymentData,
) -> WebsiteDeploymentResponse:
    """将已求值官网部署数据转换为公开响应，不暴露服务器内部目录路径。"""
    return WebsiteDeploymentResponse.model_validate(deployment)


def to_android_release_response(release: AndroidReleaseData) -> AndroidReleaseResponse:
    """将已求值 Android 发布数据转换为管理端响应。"""
    return AndroidReleaseResponse.model_validate(release)


def to_android_release_page_response(
    page: AndroidReleasePageData,
) -> AndroidReleasePageResponse:
    """按原有倒序转换 Android 发布分页数据。"""
    return AndroidReleasePageResponse(
        items=[to_android_release_response(item) for item in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )
