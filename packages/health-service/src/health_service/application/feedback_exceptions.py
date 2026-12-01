"""定义不依赖 HTTP 的反馈业务失败类型。"""


class FeedbackNotFound(Exception):
    """反馈不存在或不属于当前用户及提交渠道。"""


class FeedbackAlreadyReplied(Exception):
    """反馈已收到官方回复，不允许追加或覆盖。"""


class FeedbackInputInvalid(Exception):
    """反馈正文、分页或来源不符合业务边界。"""
