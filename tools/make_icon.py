"""Рисует иконку CatNesting (голова кота с зелёными глазами) -> assets/CatNesting.ico и .png"""
import os
from PIL import Image, ImageDraw

def draw(size=512):
    S = size * 4
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = S / 512.0
    P = lambda pts: [(x * k, y * k) for x, y in pts]
    d.rounded_rectangle([16*k, 16*k, 496*k, 496*k], radius=110*k, fill=(24, 25, 32, 255))
    cat = (12, 12, 14, 255)
    d.polygon(P([(110, 230), (120, 90), (225, 175)]), fill=cat)
    d.polygon(P([(402, 230), (392, 90), (287, 175)]), fill=cat)
    d.ellipse(P([(96, 150), (416, 430)])[0] + P([(96, 150), (416, 430)])[1], fill=cat)
    d.polygon(P([(135, 215), (140, 130), (200, 180)]), fill=(60, 36, 44, 255))
    d.polygon(P([(377, 215), (372, 130), (312, 180)]), fill=(60, 36, 44, 255))
    g = (139, 224, 74, 255)
    for cx in (200, 312):
        d.ellipse([(cx-42)*k, (270-42)*k, (cx+42)*k, (270+42)*k], fill=g)
        d.ellipse([(cx-13)*k, (270-30)*k, (cx+13)*k, (270+30)*k], fill=(10, 12, 8, 255))
        d.ellipse([(cx+6)*k, (270-22)*k, (cx+16)*k, (270-12)*k], fill=(255, 255, 255, 230))
    d.polygon(P([(244, 330), (268, 330), (256, 346)]), fill=(255, 140, 160, 255))
    for sgn in (-1, 1):
        for dy in (0, 16, 32):
            d.line(P([(256 + sgn*40, 346 + dy*0.3), (256 + sgn*125, 330 + dy)]), fill=(200, 200, 205, 255), width=int(3*k))
    return im.resize((size, size), Image.LANCZOS)

if __name__ == "__main__":
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
    os.makedirs(here, exist_ok=True)
    im = draw(512)
    im.save(os.path.join(here, "CatNesting.png"))
    im.save(os.path.join(here, "CatNesting.ico"), sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(16,16)])
    print("icon ok")
