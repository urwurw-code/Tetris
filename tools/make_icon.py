#!/usr/bin/env python3
"""Сгенерировать иконки приложения из векторной геометрии.

Запуск из корня проекта:
    python tools/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
SIZE = 1024  # рисуем с запасом и уменьшаем сглаживанием


def shade(color: str, factor: float) -> tuple[int, int, int]:
    color = color.lstrip("#")
    r, g, b = (int(color[i:i + 2], 16) for i in (0, 2, 4))
    return tuple(min(255, int(component * factor)) for component in (r, g, b))


def rounded_mask(radius: int) -> Image.Image:
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (28, 28, SIZE - 29, SIZE - 29), radius=radius, fill=255
    )
    return mask


def make_icon() -> Image.Image:
    # Тёмный вертикальный градиент.
    gradient = Image.new("RGB", (SIZE, SIZE))
    draw = ImageDraw.Draw(gradient)
    top, bottom = (28, 34, 60), (8, 10, 18)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        draw.line(
            (0, y, SIZE, y),
            fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)),
        )

    background = gradient.convert("RGBA")

    # Мягкое цветное свечение под фигурой.
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((100, 330, 924, 960), fill=(0, 170, 220, 58))
    glow = glow.filter(ImageFilter.GaussianBlur(130))
    background = Image.alpha_composite(background, glow)

    mask = rounded_mask(210)
    background.putalpha(mask)
    draw = ImageDraw.Draw(background)
    draw.rounded_rectangle(
        (28, 28, SIZE - 29, SIZE - 29),
        radius=210,
        outline=(88, 98, 156, 255),
        width=16,
    )

    # Т-образный тетромино из четырёх объёмных блоков.
    block, gap = 218, 26
    width = 3 * block + 2 * gap
    height = 2 * block + gap
    left = (SIZE - width) // 2
    top_y = (SIZE - height) // 2 - 4
    placements = [
        (1, 0, "#b052ff"),
        (0, 1, "#00e5ff"),
        (1, 1, "#4cd964"),
        (2, 1, "#ff9f0a"),
    ]

    shadow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    for col, row, _ in placements:
        x = left + col * (block + gap)
        y = top_y + row * (block + gap)
        shadow_draw.rounded_rectangle(
            (x + 2, y + 16, x + block + 2, y + block + 16),
            radius=44,
            fill=(0, 0, 0, 175),
        )
    shadow = shadow.filter(ImageFilter.GaussianBlur(20))
    background = Image.alpha_composite(background, shadow)
    background.putalpha(mask)
    draw = ImageDraw.Draw(background)

    for col, row, color in placements:
        x = left + col * (block + gap)
        y = top_y + row * (block + gap)
        # Тёмный торец, тело и блик сверху — как у блоков в игре.
        draw.rounded_rectangle(
            (x, y, x + block, y + block), radius=42, fill=shade(color, 0.48)
        )
        draw.rounded_rectangle(
            (x + 13, y + 10, x + block - 13, y + block - 17),
            radius=33,
            fill=color,
        )
        draw.rounded_rectangle(
            (x + 30, y + 25, x + block - 30, y + 55),
            radius=12,
            fill=shade(color, 1.30),
        )

    return background


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    icon = make_icon()
    image = icon.resize((512, 512), Image.Resampling.LANCZOS)
    image.save(ASSETS / "tetris.png", optimize=True)
    image.save(
        ASSETS / "tetris.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)],
    )
    print(f"Icons written to {ASSETS}")


if __name__ == "__main__":
    main()
