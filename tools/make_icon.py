"""Рисует иконку PC Cleaner: assets/icon.ico (16–256) и assets/icon.png. Нужен Pillow (только для разработки)."""

from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFilter

S = 1024  # рисуем крупно и уменьшаем — так края гладкие
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "assets")


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw() -> Image.Image:
    # фон: скруглённый квадрат с диагональным градиентом
    grad = Image.new("RGB", (S, S))
    top, bottom = (40, 110, 230), (30, 200, 160)
    px = grad.load()
    for y in range(S):
        for x in range(0, S, 4):
            c = lerp(top, bottom, (x + y) / (2 * S))
            for dx in range(4):
                px[x + dx, y] = c
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), radius=210, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # мягкая тень под метлой
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.polygon([(300, 640), (560, 900), (330, 930), (210, 810)], fill=(0, 0, 0, 90))
    shadow = shadow.filter(ImageFilter.GaussianBlur(30))
    img = Image.alpha_composite(img, shadow)

    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    # ручка
    d.line([(760, 200), (470, 560)], fill=white, width=70)
    d.ellipse((725, 165, 795, 235), fill=white)
    # перевязка
    d.polygon([(420, 500), (540, 600), (500, 650), (380, 550)], fill=(255, 220, 120, 255))
    # щётка
    d.polygon([(380, 550), (500, 650), (330, 880), (190, 760)], fill=white)
    for i in range(5):  # прутья
        t = i / 4
        x0, y0 = 380 + (500 - 380) * t, 550 + (650 - 550) * t
        x1, y1 = 190 + (330 - 190) * t, 760 + (880 - 760) * t
        d.line([(x0, y0), (x1, y1)], fill=(40, 120, 220, 255), width=12)
    # искры чистоты
    for cx, cy, r in ((690, 640, 70), (800, 520, 40), (610, 780, 34)):
        d.polygon(
            [
                (cx, cy - r),
                (cx + r * 0.28, cy - r * 0.28),
                (cx + r, cy),
                (cx + r * 0.28, cy + r * 0.28),
                (cx, cy + r),
                (cx - r * 0.28, cy + r * 0.28),
                (cx - r, cy),
                (cx - r * 0.28, cy - r * 0.28),
            ],
            fill=(255, 245, 170, 255),
        )
    return img


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    big = draw()
    png = big.resize((256, 256), Image.LANCZOS)
    png.save(os.path.join(OUT, "icon.png"))
    big.resize((64, 64), Image.LANCZOS).save(os.path.join(OUT, "icon-64.png"))
    for n in (36, 48, 72):  # логотип в боковом меню под разный масштаб экрана
        big.resize((n, n), Image.LANCZOS).save(os.path.join(OUT, f"logo-{n}.png"))
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.ico"), sizes=sizes)


if __name__ == "__main__":
    main()
