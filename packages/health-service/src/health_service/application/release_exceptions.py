"""定义官网部署与 Android 发布用例的稳定业务异常。"""


class ReleaseInputInvalid(Exception):
    """表示发布请求参数、表单结构或上传文件内容不合法。"""


class ReleaseConflict(Exception):
    """表示版本号重复、版本码未严格递增或目标文件冲突。"""


class ReleaseStorageUnavailable(Exception):
    """表示发布根目录未配置、不可读写或底层磁盘操作失败。"""
