"""Собирает иконку приложения из исходного арта.

Запуск:  python tools/make_icon.py
На выходе: src/resources/app.png (512x512) и src/resources/app.ico (мультиразмерный).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "resources"
AVATAR = SRC / "avatar.jpg"
PNG_OUT = SRC / "app.png"
ICO_OUT = SRC / "app.ico"


def _gradient_ring(size: int, margin: int, width: int) -> Image.Image:
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = layer.load()
    cx = cy = size / 2
    r_outer = size / 2 - margin
    r_inner = r_outer - width
    for y in range(size):
        for x in range(size):
            dx, dy = x + 0.5 - cx, y + 0.5 - cy
            dist = (dx * dx + dy * dy) ** 0.5
            if r_inner <= dist <= r_outer:
                t = (x + y) / (2 * size)
                r = int(255 * (0.98 - 0.10 * t))
                g = int(72 + 86 * t)
                b = int(54 + 26 * t)
                edge = min(dist - r_inner, r_outer - dist)
                a = int(255 * min(1.0, edge / 1.2))
                px[x, y] = (r, g, b, a)
    return layer


def make_icon() -> None:
    if not AVATAR.exists():
        raise SystemExit(f"Не найден исходник: {AVATAR}")

    size = 512
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    art = Image.open(AVATAR).convert("RGB")
    art = art.resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((38, 38, size - 38, size - 38), fill=255)

    # Тёмная подложка под фото, чтобы светлый арт не сливался с фоном панели задач.
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(base).ellipse((22, 22, size - 22, size - 22), fill=(18, 19, 24, 255))

    # Лёгкое красное свечение вокруг кольца.
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((14, 14, size - 14, size - 14), outline=(255, 64, 52, 190), width=18)
    glow = glow.filter(ImageFilter.GaussianBlur(10))

    canvas.alpha_composite(glow)
    canvas.alpha_composite(base)

    photo_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    photo_layer.paste(art, (0, 0), mask)
    canvas.alpha_composite(photo_layer)

    # Тонкая внутренняя обводка для аккуратности на светлой панели задач.
    inner = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(inner).ellipse((37, 37, size - 37, size - 37), outline=(255, 255, 255, 60), width=3)
    canvas.alpha_composite(inner)

    ring = _gradient_ring(size, margin=20, width=16)
    canvas.alpha_composite(ring)

    canvas.save(PNG_OUT, "PNG")
    ico_base = canvas.resize((256, 256), Image.Resampling.LANCZOS)
    ico_base.save(
        ICO_OUT,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Готово: {PNG_OUT}")
    print(f"Готово: {ICO_OUT}")


if __name__ == "__main__":
    make_icon()
