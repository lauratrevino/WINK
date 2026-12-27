"""Recolors the WINK character's clothing to a school's colors.

Each picture has a mask in static/images/masks: red marks the clothing that
takes the school's main color, green the parts that take its accent color."""
import functools
import io
import os

from PIL import Image, ImageChops, ImageStat

from .. import config

ART = {
    "avatar": "WINK.png",
    "landing": "landing-hero.jpg",
    "register": "login-hero.jpg",
    "documents": "1786784699860_wink-hero.png",
    "help": "HelpWINK.png",
}


def art_path(name):
    return os.path.join(config.BASE_DIR, "static", "images", ART[name])


def _tint(image, mask, color):
    """Paints `color` into the masked area, keeping the original shading."""
    if not mask.getbbox():
        return image
    gray = image.convert("L")
    middle = ImageStat.Stat(gray, mask.point(lambda v: 255 if v > 200 else 0)).median[0] or 128
    channels = []
    for i in (1, 3, 5):
        target = int(color[i:i + 2], 16)
        channels.append(gray.point([
            min(255, round(target * v / middle) if v <= middle
                else round(target + (255 - target) * (v - middle) / (255 - middle) * 0.6))
            for v in range(256)]))
    return Image.composite(Image.merge("RGB", channels), image, mask)


@functools.lru_cache(maxsize=64)
def recolored(name, primary, accent):
    """Returns (bytes, mimetype) for one picture in one school's colors."""
    source = Image.open(art_path(name))
    alpha = source.getchannel("A") if "A" in source.getbands() else None
    image = source.convert("RGB")
    stem = os.path.splitext(ART[name])[0]
    mask = Image.open(os.path.join(config.BASE_DIR, "static", "images", "masks", stem + ".png")).convert("RGB")
    red, green, _ = mask.split()
    image = _tint(_tint(image, red, primary), green, accent)
    out = io.BytesIO()
    if alpha:
        image.putalpha(alpha)
        image.save(out, "PNG")
        return out.getvalue(), "image/png"
    image.save(out, "JPEG", quality=88)
    return out.getvalue(), "image/jpeg"
