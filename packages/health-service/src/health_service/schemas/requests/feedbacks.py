"""定义拒绝伪造字段并在长度校验前规范化的反馈请求。"""

from typing import Annotated, Literal

from ninja import Schema
from pydantic import BeforeValidator, ConfigDict, Field


def _trim(value: object) -> object:
    """去除字符串首尾空白，保留其他类型供严格字段验证拒绝。"""
    return value.strip() if isinstance(value, str) else value


def _optional_trim(value: object) -> object:
    """将空白可选字符串归一为空值。"""
    normalized = _trim(value)
    return None if normalized == "" else normalized


FeedbackContent = Annotated[str, Field(min_length=1, max_length=2000, strict=True), BeforeValidator(_trim)]
OrdinaryFeedbackChannel = Literal["android-cn", "android-intl", "ios-cn", "ios-intl", "wxapp"]


class CreateFeedbackRequest(Schema):
    """只接受类别、正文及用户自报的可选信息。"""

    model_config = ConfigDict(extra="forbid")

    category: Literal["problem", "suggestion", "other"] = Field(description="反馈类别")
    content: FeedbackContent = Field(description="反馈正文，去除首尾空白后为 1～2000 字")
    contact: Annotated[str | None, Field(max_length=200), BeforeValidator(_optional_trim)] = Field(default=None, description="自报联系方式；空白为 null")
    app_version: Annotated[str | None, Field(max_length=64), BeforeValidator(_optional_trim)] = Field(default=None, alias="appVersion", description="应用版本；空白为 null")


class ReplyFeedbackRequest(Schema):
    """只接受一次性官方回复正文。"""

    model_config = ConfigDict(extra="forbid")

    content: FeedbackContent = Field(description="官方回复正文，去除首尾空白后为 1～2000 字")


class FeedbackPageRequest(Schema):
    """限制反馈查询的分页范围。"""

    model_config = ConfigDict(extra="forbid")

    offset: int = Field(default=0, ge=0, description="从零开始的分页偏移量")
    limit: int = Field(default=20, ge=1, le=100, description="每页条数上限")


class ManagerFeedbackPageRequest(FeedbackPageRequest):
    """只允许以普通提交渠道过滤管理列表。"""

    channel: OrdinaryFeedbackChannel | None = Field(default=None, description="可选普通来源渠道")
