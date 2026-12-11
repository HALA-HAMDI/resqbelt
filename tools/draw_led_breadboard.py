#!/usr/bin/env python3
"""Draws hardware/step6b_leds_breadboard.png: hazard (2 yellow), stop (2 red) and optional green LED on breadboard 2."""
import pathlib
from PIL import Image, ImageDraw, ImageFont

S = 2
W, H = 800 * S, 430 * S
ROOT = pathlib.Path(__file__).resolve().parent.parent
im = Image.new("RGB", (W, H), (250, 250, 248)); d = ImageDraw.Draw(im)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"
F = lambda s, b=False: ImageFont.truetype(FONT % ("-Bold" if b else ""), s * S)
f12, f11, f10 = F(12), F(11), F(10)
P = lambda x, y: (x * S, y * S)
X = lambda n: 60 + 20 * n
rows = {'j': 110, 'i': 126, 'h': 142, 'g': 158, 'f': 174, 'e': 206, 'd': 222, 'c': 238, 'b': 254, 'a': 270}
TOPM, TOPP, BOTP, BOTM = 48, 72, 302, 322          # rails: top GND, top 5 V, bottom 3.3 V, bottom GND
BLUE, RED, BLK, GRY = (55, 138, 221), (226, 75, 74), (44, 44, 42), (110, 110, 110)

d.rounded_rectangle([P(40, 30), P(780, 340)], radius=10 * S, fill=(241, 239, 232), outline=(180, 178, 169), width=S)
d.rectangle([P(40, 182), P(780, 198)], fill=(225, 222, 212))
for y, c in [(TOPM - 9, BLUE), (TOPP + 9, RED), (BOTP - 9, RED), (BOTM + 9, BLUE)]:
    d.line([P(50, y), P(770, y)], fill=c, width=2 * S)


def hole(x, y):
    d.rectangle([P(x - 3.2, y - 3.2), P(x + 3.2, y + 3.2)], fill=(170, 168, 160))


for n in range(1, 32):
    for y in rows.values(): hole(X(n), y)
    if n % 6:
        for y in (TOPM, TOPP, BOTP, BOTM): hole(X(n), y)
for y, t, c in [(TOPM, "-  GND", BLUE), (TOPP, "+  5 V", (200, 40, 40)), (BOTP, "+  3.3 V", (200, 40, 40)), (BOTM, "-  GND", BLUE)]:
    d.text(P(770, y), t, font=f12, fill=c, anchor="rm")
for k, y in rows.items(): d.text(P(46, y - 7), k, font=f10, fill=(110, 110, 110))
for n in (1, 5, 10, 15, 20, 25, 30): d.text(P(X(n), 190), str(n), font=f10, fill=(90, 90, 90), anchor="mm")


def wire(pts, c, w=3):
    d.line([P(*p) for p in pts], fill=c, width=w * S, joint="curve")
    for p in (pts[0], pts[-1]): d.ellipse([P(p[0] - 3, p[1] - 3), P(p[0] + 3, p[1] + 3)], fill=c)


def resistor(a, b, label):
    (x1, y1), (x2, y2) = a, b
    d.line([P(x1, y1), P(x2, y2)], fill=(120, 120, 120), width=2 * S)
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    box = [P(mx - 5, my - 11), P(mx + 5, my + 11)] if x1 == x2 else [P(mx - 13, my - 5), P(mx + 13, my + 5)]
    d.rounded_rectangle(box, radius=3 * S, fill=(232, 200, 140), outline=(133, 79, 11), width=S)
    if x1 == x2: d.text(P(mx + 9, my), label, font=f10, fill=(100, 60, 10), anchor="lm")
    else: d.text(P(mx, my - 8), label, font=f10, fill=(100, 60, 10), anchor="mb")


def led(a, k, col, dark, up=12):
    (x1, y1), (x2, y2) = a, k
    mx, my = (x1 + x2) / 2, min(y1, y2) - up
    d.line([P(x1, y1), P(mx - 4, my)], fill=(150, 150, 150), width=2 * S)       # long leg (+)
    d.line([P(x2, y2), P(mx + 4, my)], fill=(150, 150, 150), width=2 * S)       # short leg (-)
    d.ellipse([P(mx - 9, my - 9), P(mx + 9, my + 9)], fill=col, outline=dark, width=S)
    d.text(P(x1 - 3, y1 - 3), "+", font=f12, fill=(0, 0, 0), anchor="rb")
    for p in (a, k): d.ellipse([P(p[0] - 2.5, p[1] - 2.5), P(p[0] + 2.5, p[1] + 2.5)], fill=(90, 90, 90))


def transistor(n):
    xs = [X(n), X(n + 1), X(n + 2)]; y = rows['h']
    for x in xs:
        d.line([P(x, y), P(x, y - 14)], fill=(150, 150, 150), width=2 * S)
        d.ellipse([P(x - 2.5, y - 2.5), P(x + 2.5, y + 2.5)], fill=(90, 90, 90))
    d.chord([P(xs[0] - 8, y - 32), P(xs[2] + 8, y - 8)], 180, 360, fill=(40, 40, 40))
    d.rectangle([P(xs[0] - 8, y - 20), P(xs[2] + 8, y - 12)], fill=(40, 40, 40))
    for x, t in zip(xs, "EBC"): d.text(P(x, y - 16), t, font=f10, fill=(255, 255, 255), anchor="mm")


# hazard: 2 yellow, transistor at strips 8-10, base resistor 9 -> 13, D11 on strip 13
resistor((X(2), TOPP), (X(2), rows['j']), "220")
resistor((X(4), TOPP), (X(4), rows['j']), "220")
led((X(2), rows['h']), (X(6), rows['h']), (250, 199, 60), (133, 79, 11))
led((X(4), rows['g']), (X(6), rows['g']), (250, 199, 60), (133, 79, 11), up=4)
wire([(X(6), rows['f']), (X(10), rows['f'])], GRY)
transistor(8)
wire([(X(8), rows['j']), (X(8), TOPM)], BLK)
resistor((X(9), rows['g']), (X(13), rows['g']), "1k")
wire([(X(13), rows['j']), (X(13), 14)], (127, 119, 221))
d.text(P(X(13) + 6, 16), "to J2 pin 8 (D11)", font=f12, fill=(60, 52, 137), anchor="lt")
# stop: 2 red, transistor at strips 22-24, base resistor 23 -> 27, D12 on strip 27
resistor((X(16), TOPP), (X(16), rows['j']), "220")
resistor((X(18), TOPP), (X(18), rows['j']), "220")
led((X(16), rows['h']), (X(20), rows['h']), (226, 75, 74), (121, 31, 31))
led((X(18), rows['g']), (X(20), rows['g']), (226, 75, 74), (121, 31, 31), up=4)
wire([(X(20), rows['f']), (X(24), rows['f'])], GRY)
transistor(22)
wire([(X(22), rows['j']), (X(22), TOPM)], BLK)
resistor((X(23), rows['g']), (X(27), rows['g']), "1k")
wire([(X(27), rows['j']), (X(27), 14)], (29, 158, 117))
d.text(P(X(27) + 6, 16), "to J2 pin 10 (D12)", font=f12, fill=(8, 80, 65), anchor="lt")
# green (optional): A0 -> strip 4 row a, 1k strip 4 -> 8 (row c), LED + in strip 8, - in bottom GND rail
wire([(X(4), rows['a']), (X(4), 360)], BLUE)
d.text(P(X(4) + 6, 362), "to J4 pin 2 (A0) - optional green LED", font=f12, fill=(12, 68, 124), anchor="lt")
resistor((X(4), rows['c']), (X(8), rows['c']), "1k")
led((X(8), rows['a']), (X(10), BOTM), (99, 153, 34), (39, 80, 10), up=-22)
d.text(P(400, 392), "5 V rail <- J5 pin 7   |   GND rails <- J5 pin 8 / J6 pin 8   |   3.3 V rail <- J6 pin 7", font=f11, fill=(70, 70, 70), anchor="mt")
d.text(P(400, 410), "Long LED leg (+) = side with the resistor.  2N2222 flat face towards you: E B C.  TB6612 sits further right on the same board.", font=f10, fill=(90, 90, 90), anchor="mt")
im.save(ROOT / "hardware" / "step6b_leds_breadboard.png")
print("saved hardware/step6b_leds_breadboard.png")
