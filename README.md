# Facematte In-Between Generator

Generates in-between frames for flat-color mattes, such as red/blue/black face
mattes. Each color region of two keyframes is turned into a signed distance
field and the fields are blended. Shapes grow, shrink and flow into each
other, edges stay crisp, and colors stay on the original palette.

Comes with a desktop GUI (Linux and Windows) and a command-line tool that use
the same engine.

## Features

- Any number of keyframes: each neighbouring pair gets N in-betweens
- Live frame preview with scrubbing and playback, plus a quick preview GIF
- Reads and writes PNG, JPEG, TIFF (8/16/32-bit) and OpenEXR (half/float);
  also reads WebP and BMP
- Easing curves, edge softness, shape smoothing and speck cleanup
- Automatic palette detection, tolerant of JPEG noise
- Export at reduced resolution, custom file naming, optional keyframes in the
  sequence
- Save and load sessions (`.fmsession`), dark and light themes

## Requirements

- Python 3.12 (Linux, or Windows 10/11 x64)
- About 700 MB of disk space for the Python environment
- 8 GB RAM minimum, 16 GB recommended for 4K frames

## Install and run

| | Linux | Windows |
|---|---|---|
| Install (once) | `./setup.sh` | double-click `setup.bat` |
| Start the GUI | `./run_gui.sh` | double-click `run_gui.bat` |

Keyframes, folders or a `.fmsession` file can be passed to the launcher, for
example `./run_gui.sh path/to/keyframes`.

In the app, **Help → Help notes** (F1) explains every setting.

## Command line

```bash
.venv/bin/python sdf_inbetween.py path/to/keyframes -n 24 -o out/seq --include-ends --gif 512
```

On Windows, use `.venv\Scripts\python.exe` instead. Run with `--help` for all
options.

## Project layout

| Path | Contents |
|---|---|
| `facematte_gui.py` | The GUI. The About box text is at the top of this file. |
| `sdf_inbetween.py` | Command-line tool |
| `facematte_gen/interp.py` | Palette detection, distance fields, rendering, sequence export |
| `facematte_gen/images.py` | Image reading and writing (all formats) |
| `facematte_gen/help.md` | Help notes shown in the app |

## Limitations

Large shapes that don't overlap between two keyframes melt (one shrinks while
the other grows) instead of moving. Adding a keyframe in between helps most.
Shape smoothing and speck cleanup tidy up what is left.

## License

[MIT](LICENSE)
