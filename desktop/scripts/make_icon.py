"""Draw the app icon: "BC" in ink on a yellow tile with an ink outline and a hard offset
shadow, as in the app's working-paper theme (the Loans Analytics icon's style, with its own
letters so the two apps are told apart on the taskbar).

Run with Pillow: python desktop/scripts/make_icon.py. Writes desktop/public/bcfee.png (512 px,
also the page's favicon), desktop/public/bcfee.ico (16-256 px; the window and shortcut icon).
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

YELLOW, INK = (255, 201, 60), (27, 21, 48)  # the theme's yellow and ink
OUT = Path(__file__).resolve().parents[1] / "public"
TEXT = "BC"
FONTS = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    raise SystemExit("No bold font found (Segoe UI Bold, Arial Bold or DejaVu Sans Bold).")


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
    f = font(round(big * 0.40))
    box = d.textbbox((0, 0), TEXT, font=f)
    w, h = box[2] - box[0], box[3] - box[1]
    cx, cy = (tile[0] + tile[2]) / 2, (tile[1] + tile[3]) / 2
    d.text((cx - w / 2 - box[0], cy - h / 2 - box[1]), TEXT, font=f, fill=INK)
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    draw(512).save(OUT / "bcfee.png")
    draw(256).save(
        OUT / "bcfee.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("wrote", OUT / "bcfee.png", OUT / "bcfee.ico")
