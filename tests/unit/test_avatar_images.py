"""验证头像真实解码、资源边界与安全 JPEG 输出。"""

from io import BytesIO

import pytest
from PIL import Image

from health_service.application.avatar_exceptions import AvatarInputInvalid
from health_service.infrastructure.images.avatars import encode_avatar


def _image_bytes(*, format="PNG", size=(20, 10), mode="RGB", color="red", **options):
    """生成真正可解码的测试图片而非伪造图片头。"""
    image = Image.new(mode, size, color)
    output = BytesIO()
    image.save(output, format=format, **options)
    return output.getvalue()


def _encode(content, *, max_bytes=None, max_pixels=16000000):
    """使用与生产相同的入口处理受控测试上传流。"""
    return encode_avatar(
        BytesIO(content),
        max_bytes=len(content) if max_bytes is None else max_bytes,
        max_pixels=max_pixels,
    )


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_accepts_real_static_formats_and_outputs_small_rgb_jpeg(format):
    """三个合法真实格式均输出不放大的 RGB JPEG。"""
    content = _image_bytes(format=format)
    with Image.open(BytesIO(_encode(content))) as result:
        result.load()
        assert result.format == "JPEG"
        assert result.mode == "RGB"
        assert result.size == (20, 10)
        assert result.getpixel((10, 5))[0] > 240


def test_applies_orientation_before_scaling_and_strips_metadata():
    """旋转方向、比例和实际像素正确，原始 EXIF、ICC 及文字均不保留。"""
    image = Image.new("RGB", (800, 400), "red")
    image.paste("blue", (400, 0, 800, 400))
    exif = Image.Exif()
    exif[274] = 6
    exif[271] = "private-camera"
    source = BytesIO()
    image.save(source, format="JPEG", exif=exif, icc_profile=b"private-icc")
    with Image.open(BytesIO(_encode(source.getvalue()))) as result:
        result.load()
        assert result.size == (256, 512)
        assert result.getpixel((128, 80))[0] > 240
        assert result.getpixel((128, 430))[2] > 240
        assert not result.getexif()
        assert "exif" not in result.info
        assert "icc_profile" not in result.info
        assert b"private-camera" not in result.tobytes()


def test_transparency_uses_white_without_upscaling():
    """透明 PNG 的实际 JPEG 像素为白色，且保留小图尺寸。"""
    content = _image_bytes(size=(13, 7), mode="RGBA", color=(0, 0, 0, 0))
    with Image.open(BytesIO(_encode(content))) as result:
        assert result.size == (13, 7)
        assert result.mode == "RGB"
        assert all(channel >= 250 for channel in result.getpixel((6, 3)))


def test_palette_transparency_is_also_composited_on_white():
    """调色板 PNG 的透明索引不能被当作不透明黑色处理。"""
    image = Image.new("P", (7, 9), 0)
    image.putpalette([0, 0, 0] * 256)
    source = BytesIO()
    image.save(source, format="PNG", transparency=0)
    with Image.open(BytesIO(_encode(source.getvalue()))) as result:
        assert result.size == (7, 9)
        assert min(result.getpixel((3, 4))) >= 250


def test_byte_limit_is_enforced_before_opening_decoder(monkeypatch):
    """不能先运行图片库再判断超限，也不信任流的 size 属性。"""
    def forbidden_open(*args, **kwargs):
        """若在字节限制前调用解码器则立即失败。"""
        raise AssertionError("不应调用图片解码器")

    monkeypatch.setattr(Image, "open", forbidden_open)
    with pytest.raises(AvatarInputInvalid):
        _encode(b"oversized", max_bytes=3)


def test_exact_byte_and_pixel_limits_are_accepted_but_excess_is_rejected():
    """字节和像素的等号边界允许通过，多一个字节或像素则拒绝。"""
    content = _image_bytes(size=(10, 10))
    with Image.open(BytesIO(_encode(content, max_pixels=100))) as result:
        assert result.size == (10, 10)
    with pytest.raises(AvatarInputInvalid):
        _encode(content, max_bytes=len(content) - 1)
    with pytest.raises(AvatarInputInvalid):
        _encode(content, max_pixels=99)


@pytest.mark.parametrize("content", [b"", b"not-an-image", b"<svg></svg>"])
def test_rejects_empty_forged_and_svg_content_without_library_details(content):
    """无效输入统一使用安全异常，不泄露图片库诊断。"""
    with pytest.raises(AvatarInputInvalid, match="^头像内容无效$"):
        _encode(content, max_bytes=max(1, len(content)))


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_rejects_damaged_supported_containers(format):
    """具有合法图片头但实际像素截断的容器不能发布。"""
    content = _image_bytes(format=format, size=(40, 30))
    with pytest.raises(AvatarInputInvalid):
        _encode(content[:-20])


@pytest.mark.parametrize("format", ["GIF", "WEBP", "PNG"])
def test_rejects_animation_including_supported_container_formats(format):
    """帧数边界涵盖动画 WebP、APNG 及不支持的 GIF。"""
    source = BytesIO()
    Image.new("RGB", (8, 8), "red").save(
        source,
        format=format,
        save_all=True,
        append_images=[Image.new("RGB", (8, 8), "blue")],
        duration=100,
        loop=0,
    )
    with pytest.raises(AvatarInputInvalid):
        _encode(source.getvalue())


def test_rejects_pillow_decompression_bomb_warning(monkeypatch):
    """图片库的解压炸弹警告也按无效图片拒绝，不仅检查自有像素上限。"""
    content = _image_bytes(size=(4, 4))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    with pytest.raises(AvatarInputInvalid):
        _encode(content, max_pixels=100)


@pytest.mark.parametrize("format", ["GIF", "BMP", "TIFF"])
def test_rejects_unsupported_even_when_valid_single_frame(format):
    """真实可解码但不在允许集合内的单帧格式也必须拒绝。"""
    with pytest.raises(AvatarInputInvalid):
        _encode(_image_bytes(format=format))
