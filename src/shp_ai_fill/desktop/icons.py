"""The AI Fill app and tray icons, drawn with Pillow (no SVG renderer needed)."""

from pathlib import Path


def icon_image(*, tray=False, size=256):
    """Crop corners around a four-point spark: reframe and fill. Also used by the shortcut installers."""
    from PIL import Image, ImageDraw

    scale = 2
    canvas = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    unit = size * scale / 128
    background, border, foreground, accent = (
        ("#181818", "#ffffff", "#e8e8e8", "#e8e8e8") if tray
        else ("#16181d", "#ff9f43", "#e6e8ee", "#ff9f43"))

    def at(*values):
        return [value * unit for value in values]

    draw.rounded_rectangle(at(6, 6, 122, 122), radius=14 * unit, fill=background,
                           outline=border, width=round(5.5 * unit))
    stroke = round(8 * unit)
    for line in ((27, 27, 57, 27), (27, 27, 27, 57), (101, 101, 71, 101), (101, 101, 101, 71)):
        draw.line(at(*line), fill=foreground, width=stroke)
        for x, y in (line[:2], line[2:]):
            draw.ellipse(at(x - 4, y - 4, x + 4, y + 4), fill=foreground)
    cx = cy = 64
    spark = [(cx, cy - 26), (cx + 7, cy - 7), (cx + 26, cy), (cx + 7, cy + 7),
             (cx, cy + 26), (cx - 7, cy + 7), (cx - 26, cy), (cx - 7, cy - 7)]
    draw.polygon([(x * unit, y * unit) for x, y in spark], fill=accent)
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def write_icon(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # WinForms/System.Drawing can misread PNG-compressed ICO frames; use native DIB frames.
    icon_image().save(path, format="ICO", bitmap_format="bmp",
                      sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
