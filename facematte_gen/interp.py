"""In-between frames for flat-color mattes by blending per-color SDFs.

Each keyframe is snapped to a small palette and treated as a label map. For
every label we compute a signed distance field (positive inside), blend the
fields of neighbouring keyframes, and give each pixel the label with the
highest blended distance. The margin between the top two labels gives an
optional anti-aliased edge of configurable width.
"""
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.ndimage import distance_transform_edt as edt

from . import images


class Cancelled(Exception):
    pass


EASINGS = OrderedDict([
    ("linear", ("Linear", lambda t: t)),
    ("ease-in", ("Ease in", lambda t: t * t)),
    ("ease-out", ("Ease out", lambda t: 1 - (1 - t) ** 2)),
    ("ease-in-out", ("Ease in-out", lambda t: t * t * (3 - 2 * t))),
    ("smoother", ("Ease in-out (strong)", lambda t: t ** 3 * (t * (6 * t - 15) + 10))),
])

GIF_MODES = ("ping-pong", "loop", "once")


@dataclass
class Params:
    inbetweens: int = 8
    easing: str = "linear"
    softness: float = 1.0        # anti-aliased edge width in px; 0 = hard edges
    smooth_sigma: float = 0.0    # rounds shapes in the in-betweens (px)
    min_island: int = 0          # remove stray specks smaller than this (px area)
    scale: float = 1.0           # working/output resolution relative to source
    include_keys: bool = True    # write the keyframes into the sequence too
    keep_key_pixels: bool = False  # write keyframes untouched instead of re-rendered
    float_is_linear: bool = True   # float images (EXR) hold linear values
    min_coverage: float = 0.001  # palette: ignore colors covering less than this
    merge_tol: float = 24.0      # palette: merge colors closer than this (8-bit RGB)
    max_colors: int = 8


@dataclass
class OutputSpec:
    folder: Path
    fmt: str = "same"            # "same" or a key of images.FORMATS
    depth: int = 0               # 0 = same as source
    prefix: str = "inbetween_"
    start: int = 1
    pad: int = 4
    jpeg_quality: int = 95


@dataclass
class GifSpec:
    path: Path
    size: int = 512
    fps: float = 12.0
    mode: str = "ping-pong"


@dataclass
class Palette:
    values: np.ndarray    # (K, 3) float32, in the source's encoding
    display: np.ndarray   # (K, 3) uint8 sRGB
    coverage: np.ndarray  # (K,) fraction of pixels
    linear: bool          # values are linear (float source)

    @property
    def key(self):
        return (self.display.tobytes(), self.linear)

    def hex(self):
        return ["#%02x%02x%02x" % tuple(int(v) for v in c) for c in self.display]


@dataclass
class Keyframe:
    path: Path
    rgb: np.ndarray       # source values at working resolution
    info: images.ImageInfo
    labels: np.ndarray    # (H, W) uint8
    raw: np.ndarray       # (K, H, W) signed distances
    delta: np.ndarray = None  # smoothed - raw, when smoothing is on
    small: np.ndarray = None  # pixels of genuinely small regions (speck cleanup)
    factor: float = 1.0   # pixels relative to the export resolution


@dataclass
class RunResult:
    frames: list = field(default_factory=list)
    gif: Path = None
    palette: Palette = None


# -- helpers -----------------------------------------------------------------

def natural_key(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(path).name)]


def list_images(folder):
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and images.is_image(p)),
                  key=natural_key)


def expand_inputs(inputs):
    """Files stay in the given order; folders expand to their images, sorted."""
    paths = []
    for p in map(Path, inputs):
        paths.extend(list_images(p) if p.is_dir() else [p])
    return paths


def ease(t, easing):
    return EASINGS[easing][1](t)


def pack(rgb8):
    """uint8 RGB -> one uint32 per pixel, so unique() works on scalars."""
    a = rgb8.reshape(-1, 3).astype(np.uint32)
    return (a[:, 0] << 16) | (a[:, 1] << 8) | a[:, 2]


def unpack(packed):
    return np.stack([(packed >> 16) & 255, (packed >> 8) & 255, packed & 255], -1)


def _scaled(params, factor):
    """Params with pixel-sized settings converted to a different resolution."""
    if factor == 1:
        return params
    soft = params.softness * factor
    return replace(params,
                   softness=max(soft, 0.5) if params.softness > 0 else 0.0,
                   smooth_sigma=params.smooth_sigma * factor,
                   min_island=int(round(params.min_island * factor * factor)))


# -- palette -----------------------------------------------------------------

def detect_palette(paths, params, sample=16, size=1024):
    """Find the flat colors shared by the keyframes (sampled, downscaled)."""
    idx = sorted(set(np.linspace(0, len(paths) - 1, min(len(paths), sample)).round().astype(int)))
    keys, values, linear = [], [], None
    for i in idx:
        rgb, info = images.read_image(paths[i])
        lin = info.is_float and params.float_is_linear
        linear = lin if linear is None else linear
        h, w = rgb.shape[:2]
        f = min(1.0, size / max(h, w))
        if f < 1:  # nearest keeps exact colors
            rgb = cv2.resize(rgb, (max(1, round(w * f)), max(1, round(h * f))),
                             interpolation=cv2.INTER_NEAREST)
        keys.append(pack(images.to_display8(rgb, lin)))
        values.append(rgb.reshape(-1, 3))
    keys, values = np.concatenate(keys), np.concatenate(values)

    uniq, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    inverse = inverse.ravel()
    colors = unpack(uniq).astype(np.float32)
    total = counts.sum()
    chosen = []
    for i in np.argsort(-counts):
        if counts[i] < params.min_coverage * total and chosen:
            break
        if all(np.linalg.norm(colors[i] - colors[j]) > params.merge_tol for j in chosen):
            chosen.append(i)
            if len(chosen) >= params.max_colors:
                break
    chosen = np.array(chosen)

    # Source value of each palette color = mean of the pixels with that exact key.
    mean = np.stack([np.bincount(inverse, values[:, c], len(uniq)) for c in range(3)], -1)
    mean = (mean / counts[:, None]).astype(np.float32)

    nearest = ((colors[:, None] - colors[chosen][None]) ** 2).sum(-1).argmin(1)
    coverage = np.bincount(nearest, counts, len(chosen)) / total
    return Palette(mean[chosen], colors[chosen].astype(np.uint8), coverage, bool(linear))


def snap_labels(display8, palette):
    """Nearest palette color per pixel (removes anti-aliasing and noise)."""
    uniq, inverse = np.unique(pack(display8), return_inverse=True)
    colors = unpack(uniq).astype(np.int32)
    d = ((colors[:, None] - palette.display[None].astype(np.int32)) ** 2).sum(-1)
    return d.argmin(1).astype(np.uint8)[inverse.ravel()].reshape(display8.shape[:2])


# -- fields ------------------------------------------------------------------

def sdf(mask):
    """Signed distance in pixels to the region edge, positive inside."""
    big = float(max(mask.shape))
    if not mask.any():  # absent color: far outside, so it grows in from nothing
        return np.full(mask.shape, -big, np.float32)
    if mask.all():
        return np.full(mask.shape, big, np.float32)
    # Half-pixel offset puts the zero level on the boundary between pixels.
    inside = edt(mask) - 0.5
    outside = edt(~mask) - 0.5
    return np.where(mask, inside, -outside).astype(np.float32)


def prepare_keyframe(path, palette, params, max_size=None):
    rgb, info = images.read_image(path)
    h, w = rgb.shape[:2]
    factor = params.scale
    if max_size:
        factor = min(factor, max_size / max(h, w))
    rgb = images.resize(rgb, factor)
    p = _scaled(params, factor / params.scale)

    labels = snap_labels(images.to_display8(rgb, palette.linear), palette)
    K = len(palette.values)
    raw = np.stack([sdf(labels == k) for k in range(K)])
    key = Keyframe(Path(path), rgb, info, labels, raw, factor=factor / params.scale)
    if p.smooth_sigma > 0:
        key.delta = np.stack([ndimage.gaussian_filter(raw[k], p.smooth_sigma) - raw[k]
                              for k in range(K)])
    if p.min_island > 0:
        key.small = np.zeros(labels.shape, bool)
        for k in range(K):
            lab, n = ndimage.label(labels == k)
            if n:
                small = np.bincount(lab.ravel()) < p.min_island
                small[0] = False
                key.small |= small[lab]
    return key


# -- rendering ---------------------------------------------------------------

def classify(a, b, t, params):
    """Blend two keyframes' fields at eased time t -> (best, second, weight)."""
    p = _scaled(params, a.factor)
    d = a.raw * np.float32(1 - t)
    d += b.raw * np.float32(t)
    if a.delta is not None and b.delta is not None:
        s = 4 * t * (1 - t)  # smoothing fades out towards the keyframes
        d += a.delta * np.float32(s * (1 - t))
        d += b.delta * np.float32(s * t)

    if d.shape[0] == 1:
        best = np.zeros(d.shape[1:], np.uint8)
        return best, best, np.ones(best.shape, np.float32)
    top = np.argpartition(-d, 1, axis=0)[:2]  # [0] = largest, [1] = second
    d1 = np.take_along_axis(d, top[:1], 0)[0]
    d2 = np.take_along_axis(d, top[1:2], 0)[0]
    best, second = top[0].astype(np.uint8), top[1].astype(np.uint8)
    if p.softness > 0:
        w = np.clip(0.5 + (d1 - d2) / (2 * p.softness), 0.5, 1.0).astype(np.float32)
    else:
        w = np.ones(best.shape, np.float32)
    if p.min_island > 0:
        _remove_specks(best, second, w, a, b, p.min_island, d.shape[0])
    return best, second, w


def _remove_specks(best, second, w, a, b, threshold, K):
    """Hand small islands to their runner-up color, unless they are genuine
    small features of a keyframe (those would otherwise flicker away)."""
    genuine = np.zeros(best.shape, bool)
    for key in (a, b):
        if key.small is not None:
            genuine |= key.small & (key.labels == best)
    removed = np.zeros(best.shape, bool)
    for k in range(K):
        mask = best == k
        lab, n = ndimage.label(mask)
        if not n:
            continue
        sizes = np.bincount(lab.ravel(), minlength=n + 1)
        keep = np.bincount(lab[genuine & mask], minlength=n + 1) > 0
        spurious = (sizes < threshold) & ~keep
        spurious[0] = False
        if spurious.any():
            removed |= spurious[lab]
    if removed.any():
        old = best[removed]
        best[removed] = second[removed]
        second[removed] = old
        halo = ndimage.binary_dilation(removed, iterations=2)
        w[halo] = 1.0  # no faint outline where the speck was


def compose(colors, best, second, w):
    colors = np.asarray(colors, np.float32)
    out = colors[best]
    if (w < 1).any():
        out *= w[..., None]
        out += colors[second] * (1 - w)[..., None]
    return out


def render_frame(a, b, j, palette, params):
    """Frame j of the pair (0 = keyframe a, inbetweens + 1 = keyframe b).
    Returns (rgb in source encoding, display uint8)."""
    n = params.inbetweens
    key = a if j == 0 else b if j == n + 1 else None
    if key is not None and params.keep_key_pixels:
        return key.rgb, images.to_display8(key.rgb, palette.linear)
    t = ease(j / (n + 1), params.easing)
    best, second, w = classify(a, b, t, params)
    rgb = compose(palette.values, best, second, w)
    disp = np.clip(compose(palette.display, best, second, w) + 0.5, 0, 255).astype(np.uint8)
    return rgb, disp


# -- sequences ---------------------------------------------------------------

def frame_plan(n_keys, n):
    """(pair, j) for every frame of the sequence, keyframes included."""
    for p in range(n_keys - 1):
        for j in range(0 if p == 0 else 1, n + 2):
            yield p, j


def count_frames(n_keys, params):
    pairs = max(0, n_keys - 1)
    return pairs * params.inbetweens + (n_keys if params.include_keys and pairs else 0)


def write_gif(frames, gif):
    if gif.mode == "ping-pong" and len(frames) > 2:
        frames = frames + frames[-2:0:-1]
    pil = [Image.fromarray(f) for f in frames]
    kwargs = {} if gif.mode == "once" else {"loop": 0}
    Path(gif.path).parent.mkdir(parents=True, exist_ok=True)
    pil[0].save(gif.path, save_all=True, append_images=pil[1:],
                duration=max(20, round(1000 / gif.fps)), **kwargs)


def resolve_format(output, info):
    fmt = info.fmt if output.fmt == "same" else output.fmt
    allowed = images.FORMATS[fmt][1]
    depth = output.depth or (info.depth if output.fmt == "same" else allowed[0])
    if depth not in allowed:
        depth = max(d for d in allowed if d <= depth) if min(allowed) <= depth else allowed[0]
    return fmt, depth


def run(paths, params, output=None, gif=None, palette=None, max_size=None,
        progress=None, log=print, cancel=None):
    """Render the whole sequence. Writes frames when `output` is given and a
    preview GIF when `gif` is given; `max_size` renders at reduced size."""
    paths = [Path(p) for p in paths]
    if len(paths) < 2:
        raise ValueError("need at least two keyframes")
    if gif and output and _inside(gif.path, output.folder):
        raise ValueError("the GIF preview must be outside the export folder")
    n = params.inbetweens
    result = RunResult()

    if palette is None:
        log("detecting palette...")
        palette = detect_palette(paths, params)
    result.palette = palette
    log("palette: " + " ".join(palette.hex()))

    plan = list(frame_plan(len(paths), n))
    total = len(plan)
    done = 0
    gif_frames = []
    index = output.start if output else 0
    fmt = depth = None
    if output:
        Path(output.folder).mkdir(parents=True, exist_ok=True)

    def step(msg):
        if cancel and cancel():
            raise Cancelled()
        if progress:
            progress(done, total, msg)

    step(f"loading {paths[0].name}")
    a = prepare_keyframe(paths[0], palette, params, max_size)
    for p in range(len(paths) - 1):
        step(f"loading {paths[p + 1].name}")
        b = prepare_keyframe(paths[p + 1], palette, params, max_size)
        if b.labels.shape != a.labels.shape:
            raise ValueError(f"{b.path.name} is {b.labels.shape[1]}x{b.labels.shape[0]}, "
                             f"expected {a.labels.shape[1]}x{a.labels.shape[0]}")
        if b.info.is_float != a.info.is_float:
            log(f"warning: {b.path.name} mixes float and integer sources")
        for j in range(0 if p == 0 else 1, n + 2):
            step(f"pair {p + 1}/{len(paths) - 1}, frame {j}/{n + 1}")
            is_key = j in (0, n + 1)
            write = output and (params.include_keys or not is_key)
            rgb, disp = render_frame(a, b, j, palette, params)
            if write:
                if fmt is None:
                    fmt, depth = resolve_format(output, a.info)
                    log(f"writing {images.FORMATS[fmt][0]} at {depth}-bit to {output.folder}")
                path = Path(output.folder) / f"{output.prefix}{index:0{output.pad}d}{images.FORMATS[fmt][0]}"
                images.write_image(path, rgb, fmt, depth, palette.linear,
                                   params.float_is_linear, output.jpeg_quality)
                result.frames.append(path)
                index += 1
            if gif:
                f = min(1.0, gif.size / max(disp.shape[:2]))
                gif_frames.append(images.resize(disp, f))
            done += 1
        a = b

    if gif:
        step("writing GIF")
        write_gif(gif_frames, gif)
        result.gif = Path(gif.path)
        log(f"preview: {gif.path}")
    if progress:
        progress(total, total, "done")
    return result


def _inside(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


class PreviewEngine:
    """Low-resolution single-frame previews with a small keyframe cache."""

    def __init__(self, capacity=6):
        self._cache = OrderedDict()
        self._capacity = capacity

    def keyframe(self, path, palette, params, max_size):
        path = Path(path)
        key = (str(path), os.path.getmtime(path), max_size, palette.key, params.scale,
               params.smooth_sigma, params.min_island)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        frame = prepare_keyframe(path, palette, params, max_size)
        self._cache[key] = frame
        while len(self._cache) > self._capacity:
            self._cache.popitem(last=False)
        return frame

    def render(self, path_a, path_b, j, palette, params, max_size):
        a = self.keyframe(path_a, palette, params, max_size)
        b = self.keyframe(path_b, palette, params, max_size)
        if a.labels.shape != b.labels.shape:
            raise ValueError(f"{Path(path_b).name} and {Path(path_a).name} differ in size")
        return render_frame(a, b, j, palette, params)[1]
