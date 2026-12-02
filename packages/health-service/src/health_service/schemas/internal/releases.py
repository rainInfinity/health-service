"""定义官网部署与 Android 发布用例的已求值内部传输模型，不携带 ORM 对象。"""

from datetime import datetime

from pydantic import BaseModel, Field


class ReleasePublisherData(BaseModel):
    """保存发布操作人的公开标识投影。"""

    user_id: int = Field(description="发布者用户主键")
    username: str = Field(description="发布者当前登录用户名")


class WebsiteDeploymentData(BaseModel):
    """保存官网静态站点部署记录的完整内部投影。"""

    deployment_id: int = Field(description="部署记录主键")
    release_dir: str = Field(description="官网版本目录名")
    file_count: int = Field(description="本次部署包含的有效静态文件数")
    deployed_at: datetime = Field(description="服务端部署时间")
    published_by: ReleasePublisherData = Field(description="执行本次部署的管理账号")


class AndroidReleaseData(BaseModel):
    """保存 Android 归档 APK 发布记录的完整内部投影。"""

    release_id: int = Field(description="发布记录主键")
    version: str = Field(description="语义版本号")
    version_code: int = Field(description="Android 内部版本码")
    size_bytes: int = Field(description="APK 实际字节数")
    sha256: str = Field(description="APK 实算 64 位小写 SHA-256")
    package_id: int = Field(description="Pushy 原生基准 packageId")
    file_name: str = Field(description="正式落盘 APK 文件名")
    apk_url: str = Field(description="相对官网根路径的公开 APK 下载路径")
    released_at: datetime = Field(description="服务端发布时间")
    notes: list[str] = Field(description="规范化后的更新日志行列表")
    published_by: ReleasePublisherData = Field(description="执行本次发布的管理账号")


class AndroidReleasePageData(BaseModel):
    """保存按 id 倒序排列的 Android 发布记录分页结果。"""

    items: list[AndroidReleaseData] = Field(description="当前页发布记录")
    total: int = Field(description="发布记录总数")
    offset: int = Field(description="分页偏移量")
    limit: int = Field(description="本页条数上限")
