"""Image reading and writing for PNG, JPEG, TIFF, WebP, BMP and OpenEXR.

Pixels are handled as float32 RGB. Integer images are scaled to 0..1 and are
treated as sRGB-encoded; float images (EXR, 32-bit TIFF) are optionally
treated as scene-linear, which only matters when converting between the two.
"""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

try:
    import OpenEXR
except ImportError:  # EXR support is optional
    OpenEXR = None

READ_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".webp", ".bmp")

# format name -> (file extension, allowed bit depths); 32 means float
FORMATS = {
    "png": (".png", (8, 16)),
    "tiff": (".tif", (8, 16, 32)),
    "exr": (".exr", (16, 32)),
    "jpeg": (".jpg", (8,)),
}


@dataclass(frozen=True)
class ImageInfo:
    fmt: str        # key of FORMATS that best matches the source
    depth: int      # 8, 16 or 32; EXR uses 16 (half) or 32 (float)
    is_float: bool


def is_image(path):
    return Path(path).suffix.lower() in READ_EXTS


def read_image(path):
    """Return (rgb float32 HxWx3, ImageInfo). Alpha is ignored."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".exr":
        return _read_exr(path)

    # Decode from memory: cv2.imread can't open non-ASCII paths on Windows.
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError as e:
        raise IOError(f"could not read {path}: {e}") from e
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED) if data.size else None
    if img is None:
        raise IOError(f"could not read {path}")
    if img.ndim == 2:
        img = np.repeat(img[..., None], 3, axis=2)
    elif img.shape[2] < 3:  # grey + alpha
        img = np.repeat(img[..., :1], 3, axis=2)
    else:
        img = img[..., 2::-1]  # BGR(A) -> RGB

    fmt = {".jpg": "jpeg", ".jpeg": "jpeg", ".tif": "tiff", ".tiff": "tiff"}.get(ext, "png")
    if img.dtype == np.uint8:
        return (img / np.float32(255)).astype(np.float32), ImageInfo(fmt, 8, False)
    if img.dtype == np.uint16:
        return (img / np.float32(65535)).astype(np.float32), ImageInfo(fmt, 16, False)
    return img.astype(np.float32), ImageInfo(fmt, 32, True)


def _read_exr(path):
    if OpenEXR is None:
        raise IOError("EXR support needs the OpenEXR package (pip install OpenEXR)")
    with OpenEXR.File(str(path)) as f:
        channels = f.channels()
        # Plain files expose "RGB"/"RGBA"; layered ones use e.g. "beauty.RGBA".
        rgb_names = [k for k in channels if k.split(".")[-1] in ("RGB", "RGBA")]
        if "RGBA" in channels or "RGB" in channels:
            px = channels["RGBA" if "RGBA" in channels else "RGB"].pixels
        elif rgb_names:
            px = channels[sorted(rgb_names)[0]].pixels
        else:  # single-channel file, e.g. "Y"
            px = channels[sorted(channels)[0]].pixels
    if px.ndim == 2:
        px = px[..., None]
    if px.shape[2] < 3:
        px = np.repeat(px[..., :1], 3, axis=2)
    depth = 16 if px.dtype == np.float16 else 32
    return np.ascontiguousarray(px[..., :3], dtype=np.float32), ImageInfo("exr", depth, True)


def srgb_to_linear(x):
    x = np.clip(x, 0, None)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(x):
    x = np.clip(x, 0, None)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055).astype(np.float32)


def to_display8(rgb, linear):
    """8-bit sRGB version of an image, for palette matching and previews."""
    if linear:
        rgb = linear_to_srgb(rgb)
    return (np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8)


def resize(rgb, factor, interpolation=cv2.INTER_AREA):
    if factor == 1:
        return rgb
    h, w = rgb.shape[:2]
    size = (max(1, round(w * factor)), max(1, round(h * factor)))
    if factor > 1 and interpolation == cv2.INTER_AREA:
        interpolation = cv2.INTER_LINEAR
    return cv2.resize(rgb, size, interpolation=interpolation)


def write_image(path, rgb, fmt, depth, src_linear, float_is_linear=True, jpeg_quality=95):
    """Write float RGB `rgb` (encoded as sRGB unless `src_linear`)."""
    target_float = fmt == "exr" or (fmt == "tiff" and depth == 32)
    dst_linear = target_float and float_is_linear
    if src_linear and not dst_linear:
        rgb = linear_to_srgb(rgb)
    elif dst_linear and not src_linear:
        rgb = srgb_to_linear(rgb)

    if fmt == "exr":
        if OpenEXR is None:
            raise IOError("EXR support needs the OpenEXR package (pip install OpenEXR)")
        px = np.ascontiguousarray(rgb, dtype=np.float16 if depth == 16 else np.float32)
        header = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
        with OpenEXR.File(header, {"RGB": px}) as f:
            f.write(str(path))
        return

    if target_float:
        arr = rgb.astype(np.float32)
    else:
        scale, dtype = (255, np.uint8) if depth == 8 else (65535, np.uint16)
        arr = (np.clip(rgb, 0, 1) * scale + 0.5).astype(dtype)
    params = []
    if fmt == "png":
        params = [cv2.IMWRITE_PNG_COMPRESSION, 3]
    elif fmt == "jpeg":
        params = [cv2.IMWRITE_JPEG_QUALITY, int(jpeg_quality)]
    # Encode in memory and write ourselves (cv2.imwrite fails on non-ASCII
    # paths on Windows).
    ok, buf = cv2.imencode(FORMATS[fmt][0], np.ascontiguousarray(arr[..., ::-1]), params)
    if not ok:
        raise IOError(f"could not encode {path}")
    buf.tofile(str(path))
