#!/usr/bin/env python3

from pathlib import Path
import os
import subprocess

try:
    from PIL import Image, ImageStat
except Exception:
    Image = None
    ImageStat = None


from hyprpaper_randomizer.logger import LOGGER


EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
LUMINANCE_MIDPOINT = 127.5


def file_stat(path: Path):
    try:
        st = path.stat()
        return int(st.st_mtime), int(st.st_size)
    except Exception:
        LOGGER.debug("Failed to stat file: %s", path, exc_info=True)
        return 0, 0


def get_image_dimensions(path: Path):
    if Image is not None:
        try:
            with Image.open(path) as im:
                return im.width, im.height
        except Exception:
            LOGGER.debug("PIL failed reading dimensions for %s", path, exc_info=True)
            pass
    try:
        out = subprocess.check_output(
            ["identify", "-ping", "-format", "%w %h", str(path)],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        parts = out.decode("utf-8", "ignore").strip().split()
        if len(parts) >= 2:
            return int(parts[0]), int(parts[1])
    except Exception:
        LOGGER.debug("identify failed reading dimensions for %s", path, exc_info=True)
        pass
    LOGGER.debug("Could not determine image dimensions: %s", path)
    return None


def is_acceptable(w, h):
    """Return True if the image is non-square (landscape or portrait).

    Square images (w == h) are intentionally excluded.
    """
    if not w or not h:
        return False
    return int(w) != int(h)


def compute_luminance(path: Path):
    """Return the luminance of an image as a float in [0, 255], or None on failure.

    Pixels with alpha=0 are excluded.  The mean luminance is returned unless
    it falls within 5% of the midpoint (127.5), in which case the median is
    used instead to better distinguish light from dark images.
    """
    if Image is None or ImageStat is None:
        LOGGER.debug("PIL unavailable; luminance disabled for %s", path)
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            # Downsample for faster luminance estimation on very large images.
            im.thumbnail((256, 256))
            alpha = im.getchannel("A")
            if alpha.getbbox() is None:
                return None
            lum = im.convert("L")
            mean_lum = ImageStat.Stat(lum, mask=alpha).mean[0]
        if abs(mean_lum - LUMINANCE_MIDPOINT) <= LUMINANCE_MIDPOINT * 0.05:
            hist = lum.histogram(mask=alpha)
            total = sum(hist)
            if total == 0:
                return None
            halfway = (total - 1) // 2
            running = 0
            for value, count in enumerate(hist):
                running += count
                if running > halfway:
                    return float(value)
        return float(mean_lum)
    except Exception:
        LOGGER.debug("Failed computing luminance for %s", path, exc_info=True)
        return None


def iter_images(sources, maxdepth: int, followlinks: bool = True):
    """Yield image paths from all source directories up to maxdepth."""
    for base in sources:
        base = Path(base)
        if not base.exists():
            LOGGER.debug("Skipping missing source directory: %s", base)
            continue
        LOGGER.debug("Scanning source directory: %s (maxdepth=%s)", base, maxdepth)
        for root, dirs, files in os.walk(str(base), followlinks=followlinks):
            try:
                rel = Path(root).relative_to(base)
                # rel.parts is empty when root == base (depth 0).
                depth = len(rel.parts) if rel.parts else 0
            except Exception:
                LOGGER.debug("Failed depth calculation for root=%s base=%s", root, base, exc_info=True)
                depth = maxdepth
            if depth >= maxdepth:
                dirs[:] = []
            for f in files:
                p = Path(root) / f
                if p.suffix.lower() in EXTS:
                    yield p
