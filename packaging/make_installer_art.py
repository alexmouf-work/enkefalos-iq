"""Make the installer's pictures in the app's look: python packaging/make_installer_art.py  (needs Pillow, fonttools).

Writes packaging/art/: wizard-light.png and wizard-dark.png (the left panel, 534 x 1022, for 250 % screens and
scaled down below that), small-light.png and small-dark.png (the top-right logo, 159 x 159). Colours are the app's
tokens (web/app.css): the panel is a card (--n800) on the page (--n900), with the app's 3 px edge (--n700).
"""

from __future__ import annotations

import io
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "art"
LOGO = ROOT / "web" / "logo-1024.png"
INTER = ROOT / "web" / "fonts" / "InterVariable.woff2"

THEMES = {
    "light": {"card": "#FFFFFF", "edge": "#DCD9D4", "t1": "#111113", "t2": (17, 17, 19, 200), "shadow": 110},
    "dark": {"card": "#131211", "edge": "#1F1E1D", "t1": "#F8F8F7", "t2": (238, 237, 235, 190), "shadow": 235},
}
W, H = 534, 1022


def inter(weight: int, size: int) -> ImageFont.FreeTypeFont:
    font = instancer.instantiateVariableFont(TTFont(INTER), {"wght": weight, "opsz": 32})
    font.flavor = None
    buf = io.BytesIO()
    font.save(buf)
    buf.seek(0)
    return ImageFont.truetype(buf, size)


def standing_logo(size: int, shadow_alpha: int) -> Image.Image:
    """The logo on its soft diamond shadow, as in the app (.logo-stand)."""
    pad = size // 2
    canvas = Image.new("RGBA", (size + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
    d = int(size * 0.66)
    diamond = Image.new("L", (d * 2, d * 2), 0)
    ImageDraw.Draw(diamond).rectangle([d // 2, d // 2, d * 3 // 2, d * 3 // 2], fill=shadow_alpha)
    diamond = diamond.rotate(45, resample=Image.BICUBIC).resize((d * 2, int(d * 2 * 0.58)), Image.BICUBIC)
    diamond = diamond.filter(ImageFilter.GaussianBlur(size * 0.055))
    shadow = Image.new("RGBA", diamond.size, (0, 0, 0, 255))
    shadow.putalpha(diamond)
    cx, base = pad + size // 2, pad + int(size * 0.92)
    canvas.alpha_composite(shadow, (cx - diamond.width // 2, base - diamond.height // 2))
    logo = Image.open(LOGO).convert("RGBA").resize((size, size), Image.LANCZOS)
    canvas.alpha_composite(logo, (pad, pad))
    return canvas


def wizard(theme: str) -> Image.Image:
    t = THEMES[theme]
    im = Image.new("RGBA", (W, H), t["card"])
    ImageDraw.Draw(im).rectangle([W - 8, 0, W, H], fill=t["edge"])  # the 3 px edge at 250 %
    logo = standing_logo(300, t["shadow"])
    im.alpha_composite(logo, ((W - 8 - logo.width) // 2, 250 - logo.height // 2))
    draw = ImageDraw.Draw(im)
    title, sub = inter(600, 58), inter(400, 30)
    for text, font, fill, y in (("Enkefalos IQ", title, t["t1"], 480), ("Inference Quantizer", sub, t["t2"], 560)):
        w = draw.textlength(text, font=font)
        draw.text(((W - 8 - w) / 2, y), text, font=font, fill=fill)
    return im


def small() -> Image.Image:
    return Image.open(LOGO).convert("RGBA").resize((159, 159), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for theme in THEMES:
        wizard(theme).save(OUT / f"wizard-{theme}.png", optimize=True)
        small().save(OUT / f"small-{theme}.png", optimize=True)
    print("wrote", ", ".join(sorted(p.name for p in OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
