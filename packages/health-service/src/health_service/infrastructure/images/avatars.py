"""限量解码静态头像并生成不含原始元数据的 JPEG。"""

import warnings
from io import BytesIO
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

from health_service.application.avatar_exceptions import AvatarInputInvalid

_ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})
_CHUNK_SIZE = 64 * 1024


def encode_avatar(upload: BinaryIO, *, max_bytes: int, max_pixels: int) -> bytes:
    """先限量读取字节，再完整解码、转正并输出最长边不超过 512 的头像。"""
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("AVATAR_MAX_UPLOAD_BYTES 必须为正整数")
    if type(max_pixels) is not int or max_pixels <= 0:
        raise ValueError("AVATAR_MAX_PIXELS 必须为正整数")
    # 不信任客户端报告的 size，且在调用任何图片解码器前完成字节限制。
    source = BytesIO()
    while True:
        chunk = upload.read(min(_CHUNK_SIZE, max_bytes - source.tell() + 1))
        if not chunk:
            break
        source.write(chunk)
        if source.tell() > max_bytes:
            raise AvatarInputInvalid("头像内容无效")
    if not source.tell():
        raise AvatarInputInvalid("头像内容无效")
    source.seek(0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                if image.format not in _ALLOWED_FORMATS:
                    raise AvatarInputInvalid("头像内容无效")
                if image.width * image.height > max_pixels:
                    raise AvatarInputInvalid("头像内容无效")
                # JPEG 固定单帧，Pillow 仅为 PNG、WebP 提供帧数属性。
                if image.format != "JPEG" and image.n_frames != 1:
                    raise AvatarInputInvalid("头像内容无效")
                # verify 校验完整容器，load 保证实际像素能够解码；两者缺一不可。
                image.verify()
            source.seek(0)
            with Image.open(source) as image:
                image.load()
                oriented = ImageOps.exif_transpose(image)
                rgba = oriented.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
                rgb.thumbnail((512, 512), Image.Resampling.LANCZOS)
                output = BytesIO()
                rgb.save(output, format="JPEG", quality=85)
                return output.getvalue()
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise AvatarInputInvalid("头像内容无效") from None
