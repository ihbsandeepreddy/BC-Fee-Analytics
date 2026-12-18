"""Draw the app icon: the Devanagari letter "la" (ल) in ink on a yellow tile, as in Loans
Analytics, with a small "BC" at the bottom-right corner of the letter, like a © so the two apps are told
apart on the taskbar. Ink outline and hard offset shadow, as in the app's working-paper theme.

Run with Pillow: python desktop/scripts/make_icon.py. Writes desktop/public/bcfee.png (512 px,
also the page's favicon), desktop/public/bcfee.ico (16-256 px; the window and shortcut icon).
"""

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

YELLOW, INK = (255, 201, 60), (27, 21, 48)  # the theme's yellow and ink
OUT = Path(__file__).resolve().parents[1] / "public"
DEVANAGARI = [
    os.environ.get("BCFEE_ICON_FONT", ""),
    r"C:\Windows\Fonts\Nirmala.ttc",
    r"C:\Windows\Fonts\NirmalaB.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
]
LATIN = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def font(paths: list[str], size: int) -> ImageFont.FreeTypeFont:
    for f in paths:
        if not f:
            continue
        try:  # Nirmala.ttc: face 1 is Nirmala UI Bold on recent Windows
            return ImageFont.truetype(f, size, index=1 if f.endswith(".ttc") else 0)
        except OSError:
            continue
    raise SystemExit(f"No font found among {[p for p in paths if p]}.")


def draw(size: int) -> Image.Image:
    s = 4  # draw large, then scale down for smooth edges
    big = size * s
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pad, off = round(big * 0.04), round(big * 0.07)  # margin; hard shadow offset
    line = max(round(big * 0.038), s * 2)  # ink outline, still visible at 16 px
    r = round(big * 0.22)
    tile = (pad, pad, big - pad - off, big - pad - off)
    d.rounded_rectangle(
        (tile[0] + off, tile[1] + off, tile[2] + off, tile[3] + off), radius=r, fill=INK
    )
    d.rounded_rectangle(tile, radius=r, fill=YELLOW, outline=INK, width=line)
    f = font(DEVANAGARI, round(big * 0.54))
    box = d.textbbox((0, 0), "ल", font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    cx, cy = (tile[0] + tile[2]) / 2 - big * 0.02, (tile[1] + tile[3]) / 2 - big * 0.03
    x, y = cx - w / 2 - box[0], cy - h / 2 - box[1]
    d.text((x, y), "ल", font=f, fill=INK)
    # a small "BC" at the bottom-right corner of the letter, like a ©
    g = font(LATIN, round(big * 0.10))
    b = d.textbbox((0, 0), "BC", font=g)
    bw, bh = b[2] - b[0], b[3] - b[1]
    # near the tile's bottom-right corner, clear of its rounding, as in the sidebar mark
    ix, iy = big * 0.15, big * 0.10
    d.text((tile[2] - ix - bw - b[0], tile[3] - iy - bh - b[1]), "BC", font=g, fill=INK)
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    draw(512).save(OUT / "bcfee.png")
    draw(256).save(
        OUT / "bcfee.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("wrote", OUT / "bcfee.png", OUT / "bcfee.ico")
