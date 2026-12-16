"""Make the app logos from design/logo-source.png: cut the logo out of its black background (flood fill from the
border, soft edges), crop it square, and save the sizes in web/. Run: python design/make_logo.py design/logo-source.png web"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
im = Image.open(src).convert("RGB")
w, h = im.size
L = im.convert("L")
mask = L.point(lambda v: 255 if v <= 6 else 0)
seeds = [(x, 0) for x in range(0, w, 25)] + [(x, h - 1) for x in range(0, w, 25)] + \
        [(0, y) for y in range(0, h, 25)] + [(w - 1, y) for y in range(0, h, 25)]
for xy in seeds:
    if mask.getpixel(xy) == 255:
        ImageDraw.floodfill(mask, xy, 128)
bg = np.array(mask) == 128
fg = ~bg
Ln = np.array(L).astype(np.float32)
mx = lambda a, k: np.array(Image.fromarray(a).filter(ImageFilter.MaxFilter(k)))
ref = mx(np.where(fg, Ln, 0).astype(np.uint8), 7).astype(np.float32)
near_bg = mx((bg * 255).astype(np.uint8), 5) > 0
near_fg = mx((fg * 255).astype(np.uint8), 5) > 0
edge = near_bg & near_fg & (ref > 8)
alpha = np.where(fg, 255.0, 0.0)
alpha = np.where(edge, np.clip(Ln / np.maximum(ref, 1) * 255, 0, 255), alpha)
# smooth the alpha a little along the edge only, to remove the stair steps of the threshold
soft = np.array(Image.fromarray(alpha.astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))).astype(np.float32)
alpha = np.where(near_bg & near_fg, soft, alpha)
rgb = np.array(im).astype(np.float32)
un = np.clip(rgb * (255.0 / np.maximum(alpha, 1))[..., None], 0, 255)
rgb = np.where((near_bg & near_fg)[..., None] & (alpha[..., None] > 0), np.minimum(un, ref[..., None] + 8), rgb)
logo = Image.fromarray(np.dstack([rgb, alpha]).astype(np.uint8), "RGBA")
b = logo.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
side = int(max(b[2] - b[0], b[3] - b[1]) * 1.06)
x0, y0 = int(cx - side / 2), int(cy - side / 2)
sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
sq.paste(logo.crop((max(0, x0), max(0, y0), min(w, x0 + side), min(h, y0 + side))), (max(0, -x0), max(0, -y0)))
for size in (1024, 512, 256, 128, 64, 32):
    sq.resize((size, size), Image.LANCZOS).save(f"{out}/logo-{size}.png", optimize=True)
print("master", sq.size, "alpha", sq.getchannel("A").getextrema())
