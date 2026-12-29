"""One PNG with a clip's frames side by side, so a reviewer who cannot play it can still judge it."""
import math

from PIL import Image, ImageDraw

CHECKER = ((74, 78, 88), (92, 96, 106))
LABEL = 14
MAX_CELLS = 120


def background(size, step=8):
    tile = Image.new("RGB", (step * 2, step * 2), CHECKER[0])
    ImageDraw.Draw(tile).rectangle((step, 0, step * 2 - 1, step - 1), fill=CHECKER[1])
    ImageDraw.Draw(tile).rectangle((0, step, step - 1, step * 2 - 1), fill=CHECKER[1])
    out = Image.new("RGB", size)
    for x in range(0, size[0], step * 2):
        for y in range(0, size[1], step * 2):
            out.paste(tile, (x, y))
    return out


def build(paths, target, *, cell=192, columns=None, every=1):
    """Small sprites are enlarged by whole pixels, larger frames are scaled down. Returns the frame numbers shown."""
    shown = list(range(0, len(paths), every))
    if not shown:
        raise ValueError("This clip has no frames")
    if len(shown) > MAX_CELLS:
        raise ValueError(f"A sheet holds at most {MAX_CELLS} frames; use a larger --every")
    columns = min(columns or math.ceil(math.sqrt(len(shown) * 1.6)), len(shown))
    rows = math.ceil(len(shown) / columns)
    sheet = background((columns * cell, rows * (cell + LABEL)))
    for place, index in enumerate(shown):
        draw_cell(sheet, paths[index], place % columns, place // columns, cell, str(index))
    sheet.save(target)
    return shown


def draw_cell(sheet, path, column, row, cell, label):
    with Image.open(path) as image:
        frame = image.convert("RGBA")
    scale = cell / max(frame.size)
    if scale >= 1:
        size, method = tuple(side * int(scale) for side in frame.size), Image.Resampling.NEAREST
    else:
        size, method = tuple(max(1, round(side * scale)) for side in frame.size), Image.Resampling.LANCZOS
    frame = frame.resize(size, method)
    x, y, draw = column * cell, row * (cell + LABEL), ImageDraw.Draw(sheet)
    sheet.paste(frame, (x + (cell - size[0]) // 2, y + LABEL + (cell - size[1]) // 2), frame)
    draw.rectangle((x, y, x + cell - 1, y + LABEL - 1), fill=(24, 26, 32))
    draw.text((x + 4, y + 1), label, fill=(240, 240, 240))


def frame_at(durations, moment, *, loop):
    """The frame shown at a moment; a clip that does not repeat holds its last one. desktop/ui/playback.ts does the same."""
    total = sum(durations)
    if moment >= total:
        if not loop:
            return len(durations) - 1
        moment %= total
    for index, length in enumerate(durations):
        moment -= length
        if moment < -1e-9:
            return index
    return len(durations) - 1


def build_rows(rows, target, *, cell=192):
    """`rows` holds (name, [(frame number, path)]) per version, all with the same number of columns."""
    sheet = background((max(len(frames) for _, frames in rows) * cell, len(rows) * (cell + LABEL)))
    for row, (name, frames) in enumerate(rows):
        for column, (index, path) in enumerate(frames):
            draw_cell(sheet, path, column, row, cell, f"{name} #{index}" if column == 0 else str(index))
    sheet.save(target)
