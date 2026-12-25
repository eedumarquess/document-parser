"""PNG and JPEG uploads, decoded before any external program sees them."""

import asyncio
import io

from PIL import Image, ImageOps

from ..kernel.errors import FatalFailureError

_FORMATS = ("PNG", "JPEG")


async def to_upright_png(content: bytes) -> bytes:
    """Turns the photo as its EXIF orientation says, because Tesseract ignores it.

    Never hand an upload to Tesseract directly: it opens the files listed in anything that is not an image.
    """
    return await asyncio.to_thread(_convert, content)


def _convert(content: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(content), formats=_FORMATS) as original:
            image = ImageOps.exif_transpose(original)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise FatalFailureError("Image is not a valid PNG or JPEG", {"cause": str(error)}) from error
    if image.mode == "CMYK":
        image = image.convert("RGB")
    output = io.BytesIO()
    image.save(output, "PNG", compress_level=1)
    return output.getvalue()
