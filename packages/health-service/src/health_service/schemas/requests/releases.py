"""定义管理端发布查询请求的严格参数 Schema。"""

from ninja import Schema
from pydantic import ConfigDict, Field


class AndroidReleasePageRequest(Schema):
    """限制 Android 发布历史分页查询参数，禁止未知查询字段。"""

    model_config = ConfigDict(extra="forbid")

    offset: int = Field(default=0, ge=0, description="从零开始的分页偏移量")
    limit: int = Field(default=20, ge=1, le=100, description="每页条数上限")
