"""Generate the app icons (run once; output is committed). python3 tools/make_icons.py"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def icon(size, pad=0.0):
    img = Image.new("RGB", (size, size), "#05070f")
    d = ImageDraw.Draw(img)
    s = size * (1 - 2 * pad)
    o = size * pad
    # three candles: red, cyan, gold rising
    for k, (col, top, bot) in enumerate([("#ff4466", 0.42, 0.70), ("#00bfff", 0.30, 0.62), ("#ffd700", 0.16, 0.50)]):
        cx = o + s * (0.27 + 0.23 * k)
        w = s * 0.13
        d.line([(cx, o + s * (top - 0.07)), (cx, o + s * (bot + 0.07))], fill=col, width=max(1, int(s * 0.025)))
        d.rounded_rectangle([cx - w / 2, o + s * top, cx + w / 2, o + s * bot], radius=s * 0.02, fill=col)
    f = ImageFont.truetype(FONT, int(s * 0.17))
    d.text((size / 2, o + s * 0.86), "BALDING", font=f, fill="#e6edf3", anchor="mm")
    return img


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    icon(192, 0.08).save(OUT / "icon-192.png")
    icon(512, 0.08).save(OUT / "icon-512.png")
    icon(512, 0.18).save(OUT / "icon-maskable-512.png")  # safe zone for Android masks
    icon(180, 0.06).save(OUT / "apple-touch-icon.png")
    icon(64, 0.0).save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
