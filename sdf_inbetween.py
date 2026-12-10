#!/usr/bin/env python3
"""Generate in-between frames for flat-color mattes by blending per-color SDFs.

Inputs are two or more keyframes, or a folder of them (sorted by name). Each
consecutive pair gets N in-betweens. Reads and writes PNG, JPEG, TIFF and EXR.

Usage:
    python sdf_inbetween.py A.png B.png -n 8 -o out/
    python sdf_inbetween.py test/png -n 24 -o out/seq --include-ends --gif 512
"""
import argparse
from pathlib import Path

from facematte_gen import images, interp


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="+", type=Path, help="keyframe images or a folder")
    ap.add_argument("-n", "--frames", type=int, default=8, help="in-betweens per pair")
    ap.add_argument("-o", "--out", type=Path, default=Path("out"))
    ap.add_argument("--prefix", default="inbetween_")
    ap.add_argument("--start", type=int, default=1, help="first frame number")
    ap.add_argument("--pad", type=int, default=4, help="digits in frame numbers")
    ap.add_argument("--include-ends", action="store_true",
                    help="also write the keyframes into the sequence")
    ap.add_argument("--keep-key-pixels", action="store_true",
                    help="write keyframes untouched instead of re-rendered")
    ap.add_argument("--ease", choices=list(interp.EASINGS) + ["smooth"], default="linear")
    ap.add_argument("--softness", type=float, default=1.0,
                    help="anti-aliased edge width in px (0 = hard edges)")
    ap.add_argument("--no-aa", action="store_true", help="same as --softness 0")
    ap.add_argument("--smooth", type=float, default=0.0,
                    help="round shapes in the in-betweens (blur sigma in px)")
    ap.add_argument("--min-island", type=int, default=0,
                    help="remove stray specks smaller than this many px")
    ap.add_argument("--scale", type=float, default=1.0, help="output resolution factor")
    ap.add_argument("--format", choices=["same"] + list(images.FORMATS), default="same")
    ap.add_argument("--depth", type=int, choices=[8, 16, 32], default=0,
                    help="bit depth (32 = float); default: same as input")
    ap.add_argument("--jpeg-quality", type=int, default=95)
    ap.add_argument("--min-coverage", type=float, default=0.1,
                    help="palette: ignore colors covering less than this %%")
    ap.add_argument("--merge-tol", type=float, default=24.0,
                    help="palette: merge colors closer than this (8-bit RGB distance)")
    ap.add_argument("--max-colors", type=int, default=8)
    ap.add_argument("--no-linear", action="store_true",
                    help="float inputs (EXR) are sRGB-encoded, not linear")
    ap.add_argument("--gif", type=int, metavar="SIZE", default=0,
                    help="also write a preview GIF at SIZE px")
    ap.add_argument("--gif-path", type=Path,
                    help="GIF location (default: <out>_preview.gif next to the output folder)")
    ap.add_argument("--gif-fps", type=float, default=12.0)
    ap.add_argument("--gif-mode", choices=interp.GIF_MODES, default="ping-pong")
    args = ap.parse_args()

    paths = interp.expand_inputs(args.inputs)
    if len(paths) < 2:
        raise SystemExit("need at least two keyframes")
    params = interp.Params(
        inbetweens=args.frames,
        easing="ease-in-out" if args.ease == "smooth" else args.ease,
        softness=0.0 if args.no_aa else args.softness,
        smooth_sigma=args.smooth,
        min_island=args.min_island,
        scale=args.scale,
        include_keys=args.include_ends,
        keep_key_pixels=args.keep_key_pixels,
        float_is_linear=not args.no_linear,
        min_coverage=args.min_coverage / 100,
        merge_tol=args.merge_tol,
        max_colors=args.max_colors,
    )
    output = interp.OutputSpec(args.out, args.format, args.depth, args.prefix,
                               args.start, args.pad, args.jpeg_quality)
    gif = None
    if args.gif:
        out = args.out.resolve()
        gif = interp.GifSpec(args.gif_path or out.parent / f"{out.name}_preview.gif",
                             args.gif, args.gif_fps, args.gif_mode)

    print(f"{len(paths)} keyframes -> {interp.count_frames(len(paths), params)} frames")
    last = [None]

    def progress(done, total, msg):
        if msg != last[0] and not msg.startswith("pair"):
            print(f"[{done}/{total}] {msg}")
        last[0] = msg

    result = interp.run(paths, params, output, gif, progress=progress)
    print(f"wrote {len(result.frames)} frames to {args.out}")


if __name__ == "__main__":
    main()
