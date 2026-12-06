"""Image validation and sanitizing re-encode.

The format is sniffed by Pillow (the client's Content-Type is ignored). The pixel
count is checked from the header before any decoding, which rejects decompression
bombs cheaply. Pixels are then copied into a brand-new image and re-encoded, so no
metadata (EXIF/GPS, text chunks, comments, ICC/XMP) can survive.
"""

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

# Pillow format name -> (media type, save options)
_FORMATS: dict[str, tuple[str, dict[str, object]]] = {
    "PNG": ("image/png", {"optimize": True}),
    "JPEG": ("image/jpeg", {"quality": 90}),
    "WEBP": ("image/webp", {"quality": 90}),
}
_ALPHA_MODES = {"RGBA", "LA", "PA", "P", "RGBa", "La"}


class InvalidImageError(Exception):
    """Not a supported, safe image. The message is never shown to clients."""


@dataclass(frozen=True)
class SanitizedImage:
    data: bytes
    media_type: str
    width: int
    height: int


def sanitize_image(raw: bytes, *, max_pixels: int) -> SanitizedImage:
    try:
        # The explicit pixel check below runs before decoding, so no process-global warning
        # filter is needed (warnings.catch_warnings is not thread-safe in a threadpool).
        with Image.open(io.BytesIO(raw), formats=list(_FORMATS)) as image:
            fmt = image.format
            if fmt not in _FORMATS:  # pragma: no cover - restricted by ``formats``
                raise InvalidImageError(fmt)
            width, height = image.size
            if width < 1 or height < 1 or width * height > max_pixels:
                raise InvalidImageError("pixel limit")
            image.seek(0)  # first frame only for animated images
            # Apply the EXIF orientation now, because the EXIF itself is discarded below.
            upright = ImageOps.exif_transpose(image) or image
            has_alpha = upright.mode in _ALPHA_MODES or "transparency" in upright.info
            mode = "RGBA" if has_alpha and fmt != "JPEG" else "RGB"
            pixels = upright.convert(mode)
    except InvalidImageError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
    ) as exc:
        raise InvalidImageError(type(exc).__name__) from exc

    clean = Image.frombytes(mode, pixels.size, pixels.tobytes())  # fresh image: empty info
    media_type, options = _FORMATS[fmt]
    out = io.BytesIO()
    clean.save(out, format=fmt, **options)
    return SanitizedImage(out.getvalue(), media_type, clean.width, clean.height)
