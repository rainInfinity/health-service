"""定义头像上传成功后的受保护相对地址。"""

from ninja import Schema
from pydantic import ConfigDict, Field


class AvatarUploadResponse(Schema):
    """只暴露当前渠道的鉴权接口，不暴露存储键。"""

    model_config = ConfigDict(populate_by_name=True)

    avatar_url: str = Field(alias="avatarUrl", description="当前渠道的本人头像受保护相对地址")
