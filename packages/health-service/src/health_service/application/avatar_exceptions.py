"""定义本人头像操作的稳定业务异常。"""


class AvatarInputInvalid(Exception):
    """表示头像为空、无法安全解码或超过资源限制。"""


class AvatarNotFound(Exception):
    """表示本人未设置头像或已登记的图片文件缺失。"""
