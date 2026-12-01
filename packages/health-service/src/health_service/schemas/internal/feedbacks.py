"""定义反馈用例返回的已求值数据，不携带 ORM 或懒查询。"""

from datetime import datetime

from pydantic import BaseModel, Field


class FeedbackReplyData(BaseModel):
    """保存公开回复所需数据，不包含管理账号。"""

    content: str = Field(description="官方回复正文")
    replied_at: datetime = Field(description="服务端回复时间")


class FeedbackData(BaseModel):
    """保存完整反馈投影，提交用户标识仅供管理响应使用。"""

    feedback_id: int = Field(description="反馈主键")
    user_id: int = Field(description="提交用户主键")
    category: str = Field(description="反馈类别")
    content: str = Field(description="反馈正文")
    contact: str | None = Field(description="用户自报联系方式")
    app_version: str | None = Field(description="提交时应用版本")
    channel: str = Field(description="反馈提交渠道")
    created_at: datetime = Field(description="反馈创建时间")
    reply: FeedbackReplyData | None = Field(description="唯一官方回复；未回复为 null")


class FeedbackPageData(BaseModel):
    """保存已求值且按稳定倒序排列的反馈分页。"""

    items: list[FeedbackData] = Field(description="当前页反馈")
    total: int = Field(description="相同归属及来源条件下的总数")
    offset: int = Field(description="分页偏移量")
    limit: int = Field(description="本页条数上限")
