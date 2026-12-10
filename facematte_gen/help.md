# Facematte In-Between Generator

Generates in-between frames for flat-color mattes, such as red/blue/black
face mattes. Each color region is turned into a *signed distance field*, and
the fields of two keyframes are blended. Shapes grow, shrink and flow into
each other, edges stay crisp, and colors stay on the original palette.

## Quick start

1. **Add keyframes**: *Add files…*, *Add folder…*, or drag and drop them onto
   the window. Each pair of neighbouring keyframes gets its own in-betweens.
2. Set **In-betweens per pair**.
3. Scrub the **Frame preview** slider, or press **Play**, to check the result.
4. Choose an **Export** folder and press **Export**.

## Keyframes

- Drag rows to change the order. **Sort** orders them by file name
  (`frame_2` before `frame_10`).
- All keyframes must be the same size.
- Supported formats: PNG, JPEG, TIFF (8/16/32-bit), OpenEXR (half/float),
  WebP and BMP. Alpha channels are ignored.

## In-betweens

- **In-betweens per pair**: the number of new frames between two keyframes.
- **Easing**: changes the timing. *Ease in-out* starts and ends slowly.
- **Write keyframes into the sequence**: when this is on, the export is a
  complete, playable sequence (keyframe, in-betweens, keyframe, …). When it is
  off, only the new frames are written.
- **Keep original keyframe pixels**: copies the keyframes untouched instead of
  re-rendering them with the same edge treatment as the in-betweens.

## Shape

- **Edge softness**: width of the anti-aliased edge in pixels. Use **0** for
  hard edges that contain only the exact palette colors.
- **Shape smoothing**: rounds the jagged slivers that appear while shapes melt
  into each other. The effect fades out towards the keyframes, so they stay
  exact.
- **Speck cleanup**: removes stray islands smaller than this area (in pixels).
  Small details that also exist in the keyframes are kept, so they don't
  flicker.

## Palette

The flat colors are detected automatically and shown as swatches. Hover over
a swatch to see its value and coverage.

- **Min. coverage**: colors covering less of the image than this are treated
  as edge pixels or noise.
- **Merge tolerance**: colors closer than this count as one color. Raise it
  for JPEG input.
- **Max. colors**: upper limit on the number of detected colors.
- **Float images are linear**: EXR and 32-bit TIFF files are treated as
  linear light and converted to sRGB when exported to 8/16-bit formats.

## Export

- **Format / Bit depth**: *Same as input*, or convert to PNG, TIFF, OpenEXR
  or JPEG.
- **Resolution**: export smaller than the keyframes (75%, 50%, 25%).
- **File prefix / Numbering**: file names look like `inbetween_0001.png`.
- The app warns before overwriting existing files, and refuses to overwrite
  the keyframes themselves.

## GIF preview

- Written next to the export folder (`<folder>_preview.gif`), never inside
  it, unless you choose another file.
- **Build preview GIF** renders the whole sequence at GIF size in seconds,
  without exporting any frames.
- **Playback**: *Ping-pong* plays forwards then backwards, *Loop* repeats,
  *Once* plays a single time.

## Sessions

*File → Save session* stores the keyframe list, every setting, the export and
GIF paths and the preview position in a `.fmsession` file. Paths are also
stored relative to the session file, so a project folder can be moved or
copied with its session inside.

A `*` in the title bar means there are unsaved changes. Sessions can also be
opened by dragging a `.fmsession` file onto the window, or with
`run_gui.sh my_shot.fmsession`.

## Tips

- Large shapes that don't overlap between two keyframes **melt** (one shrinks
  while the other grows) instead of moving. Adding a keyframe in between
  helps most. Shape smoothing and speck cleanup tidy up what is left.
- The preview renders at reduced size (512, 1024 or 2048 px) to stay fast.
  The export always uses the full resolution chosen under *Export*.

## Keyboard shortcuts

| Action | Shortcut |
|---|---|
| New session | Ctrl+N |
| Open session | Ctrl+O |
| Save session | Ctrl+S |
| Save session as | Ctrl+Shift+S |
| Help | F1 |
| Quit | Ctrl+Q |

## Command line

The same engine is available without the GUI:

    python sdf_inbetween.py test/png -n 24 -o out/seq --include-ends --gif 512

Run `python sdf_inbetween.py --help` for all options.
