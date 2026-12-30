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


def to_gray(image: Image.Image) -> Image.Image:
    if image.mode.startswith("I"):  # 16-bit: a plain conversion would turn it all white
        return image.point(lambda value: value * (1 / 256)).convert("L")
    if image.has_transparency_data:
        paper = Image.new("RGBA", image.size, "white")
        return Image.alpha_composite(paper, image.convert("RGBA")).convert("L")
    return image.convert("L")


async def open_gray_page(png: bytes) -> Image.Image:
    """Decodes a page rendered by this system."""

    def decode() -> Image.Image:
        with Image.open(io.BytesIO(png)) as page:
            return to_gray(page)

    return await asyncio.to_thread(decode)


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
