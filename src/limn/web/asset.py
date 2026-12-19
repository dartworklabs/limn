"""HTTP refusals shared by manuscript and revision images."""

from limn.platform.images import AssetNotImage, AssetTooLarge, AssetTooManyPixels
from limn.web.errors import HTTPError


def asset_refusal(rel: str, error: AssetTooLarge | AssetTooManyPixels | AssetNotImage) -> HTTPError:
    """Translate an image limit or format failure into the existing asset contract."""
    match error:
        case AssetTooLarge(size=size, limit=limit):
            return HTTPError(
                413,
                "그림이 너무 커서 보내지 않습니다(%d바이트, 한도 %d바이트)." % (size, limit),
                reason="asset_too_large",
                bytes=size,
                limit=limit,
            )
        case AssetTooManyPixels(width=width, height=height, limit=limit):
            return HTTPError(
                413,
                "그림의 화소가 너무 많아 보내지 않습니다(%d×%d, 한도 %d화소)." % (width, height, limit),
                reason="asset_too_many_pixels",
                width=width,
                height=height,
                limit=limit,
            )
        case AssetNotImage():
            return HTTPError(415, "그림 파일의 내용이 확장자와 맞지 않습니다: %s" % rel, reason="asset_not_image")
