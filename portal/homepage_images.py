import io
import uuid
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from .db import run

ACCEPT = "image/png,image/jpeg,image/webp"
MAX_UPLOAD = 5 * 1024 * 1024


def prepare_image(upload, *, logo=False):
    if not upload:
        return None
    data = upload.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise ValueError("Choose an image no larger than 5 MB.")
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > 16_000_000:
                raise ValueError("Choose an image with at most 16 million pixels.")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((600, 600) if logo else (960, 960))
            image = image.convert("RGBA" if logo else "RGB")
            image.info.clear()
            output = io.BytesIO()
            if logo:
                image.save(output, "PNG", optimize=True)
            else:
                image.save(output, "JPEG", quality=85, optimize=True)
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Choose a readable PNG, JPEG or WebP image.") from error
    return ("image/png" if logo else "image/jpeg", output.getvalue())


def save_image(image):
    identifier = str(uuid.uuid4())
    run("INSERT INTO trust_homepage_image(id,mime,content) VALUES (?,?,?)", identifier, *image)
    return identifier


def image_path(identifier):
    return f"/homepage-images/{identifier}/"


def brand_logo(brand):
    if identifier := dict(brand).get("logo_image_id"):
        return image_path(identifier)
    try:
        logo = urlsplit(brand["logo_url"])
        if logo.scheme == "https" and logo.hostname and not logo.username:
            return brand["logo_url"]
    except ValueError:
        pass
    return ""
