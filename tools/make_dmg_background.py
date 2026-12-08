"""Draws the macOS disk image's window background (1x and 2x):
logo and name on top, an arrow from the app to the Applications folder.
  python tools/make_dmg_background.py <out folder>
Positions match packaging/macos/dmg_settings.py (window 660×400, icons at y=215)."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H = 660, 400
APP_X, APPS_X, ICON_Y = 170, 490, 215


def font(size: int, bold: bool = False):
    names = (["/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"]
             + ["/usr/share/fonts/truetype/dejavu/DejaVuSans" + ("-Bold" if bold else "") + ".ttf"])
    for name in names:
        try:
            f = ImageFont.truetype(name, size)
            if bold and name.endswith("SFNS.ttf"):
                try:
                    f.set_variation_by_name("Bold")
                except Exception:
                    pass
            return f
        except OSError:
            continue
    return ImageFont.load_default(size)


def draw(scale: int) -> Image.Image:
    w, h = W * scale, H * scale
    top, bottom = (247, 249, 253), (232, 238, 248)
    grad = Image.new("RGB", (1, 2))
    grad.putpixel((0, 0), top)
    grad.putpixel((0, 1), bottom)
    img = grad.resize((w, h), Image.BILINEAR).convert("RGBA")
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = w // 2, ICON_Y * scale
    gd.ellipse((cx - 260 * scale, cy - 120 * scale, cx + 260 * scale, cy + 120 * scale), fill=(77, 141, 255, 46))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(60 * scale)))
    d = ImageDraw.Draw(img)

    logo = Image.open(ROOT / "assets" / "icon.png").convert("RGBA").resize((34 * scale, 34 * scale), Image.LANCZOS)
    title_font, sub_font, small = font(22 * scale, True), font(13 * scale), font(11 * scale)
    title = "SpotiBuild"
    tw = d.textlength(title, font=title_font)
    x0 = int((w - (34 * scale + 10 * scale + tw)) / 2)
    img.alpha_composite(logo, (x0, 34 * scale))
    d.text((x0 + 44 * scale, 51 * scale), title, font=title_font, fill=(20, 23, 29), anchor="lm")
    sub = "Drag SpotiBuild into Applications to install it"
    d.text((w // 2, 88 * scale), sub, font=sub_font, fill=(91, 101, 119), anchor="mm")

    # arrow between the two icons
    y = ICON_Y * scale
    x1, x2 = (APP_X + 78) * scale, (APPS_X - 78) * scale
    arrow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arrow)
    thick = 7 * scale
    ad.rounded_rectangle((x1, y - thick // 2, x2 - 14 * scale, y + thick // 2), thick // 2, fill=(77, 141, 255, 255))
    ad.polygon([(x2, y), (x2 - 24 * scale, y - 17 * scale), (x2 - 24 * scale, y + 17 * scale)],
               fill=(77, 141, 255, 255))
    shade = Image.new("RGBA", (w, h), (35, 83, 201, 255))
    fade = Image.linear_gradient("L").rotate(90).resize((w, h))
    arrow_colored = Image.composite(shade, Image.new("RGBA", (w, h), (77, 141, 255, 255)), fade)
    arrow_colored.putalpha(arrow.getchannel("A"))
    img.alpha_composite(arrow_colored)

    d.text((w // 2, (H - 34) * scale), "Then open it from Launchpad. SpotiBuild keeps itself up to date.",
           font=small, fill=(120, 130, 148), anchor="mm")
    return img.convert("RGB")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "build/dmg")
    out.mkdir(parents=True, exist_ok=True)
    draw(1).save(out / "background.png")
    draw(2).save(out / "background@2x.png")
    print(f"wrote {out}/background.png and background@2x.png")


if __name__ == "__main__":
    main()
