#!/usr/bin/env python3
"""Draws hardware/car_full_breadboard.png: the whole car on ONE 840-point breadboard (FRDM #2 side).
LEDs (hazard + stop), buzzer, TB6612FNG, battery and motors, with the team's wire colour code."""
import pathlib
from PIL import Image, ImageDraw, ImageFont

S = 2
W, H = 1560 * S, 840 * S
ROOT = pathlib.Path(__file__).resolve().parent.parent
im = Image.new("RGB", (W, H), (250, 250, 248)); d = ImageDraw.Draw(im)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"
F = lambda s, b=False: ImageFont.truetype(FONT % ("-Bold" if b else ""), int(s * S))
f13b, f12, f11, f10, f9 = F(13, True), F(12), F(11), F(10), F(8.5)
P = lambda x, y: (x * S, y * S)
X = lambda n: 160 + 20 * n
Y0 = 200                                             # board top
rows = {'j': Y0 + 80, 'i': Y0 + 96, 'h': Y0 + 112, 'g': Y0 + 128, 'f': Y0 + 144,
        'e': Y0 + 176, 'd': Y0 + 192, 'c': Y0 + 208, 'b': Y0 + 224, 'a': Y0 + 240}
TOPM, TOPP, BOTP, BOTM = Y0 + 18, Y0 + 42, Y0 + 272, Y0 + 292   # top GND, top 5 V, bottom 3.3 V, bottom GND

COL = {  # wire colour code
    "5V": (214, 40, 40), "3V3": (240, 140, 30), "GND": (30, 30, 30), "A": (40, 160, 70), "B": (40, 100, 220),
    "STBY": (235, 235, 235), "HAZ": (240, 200, 0), "STOP": (140, 70, 190), "BUZ": (130, 130, 130),
}
RAILBLUE, RAILRED = (55, 138, 221), (226, 75, 74)

d.rounded_rectangle([P(X(0) - 20, Y0), P(X(63) + 70, Y0 + 310)], radius=10 * S, fill=(241, 239, 232),
                    outline=(180, 178, 169), width=S)
d.rectangle([P(X(0) - 20, Y0 + 152), P(X(63) + 70, Y0 + 168)], fill=(225, 222, 212))
for y, c in [(TOPM - 9, RAILBLUE), (TOPP + 9, RAILRED), (BOTP - 9, RAILRED), (BOTM + 9, RAILBLUE)]:
    d.line([P(X(0) - 10, y), P(X(63) + 10, y)], fill=c, width=2 * S)


def hole(x, y):
    d.rectangle([P(x - 3.2, y - 3.2), P(x + 3.2, y + 3.2)], fill=(170, 168, 160))


for n in range(1, 64):
    for y in rows.values(): hole(X(n), y)
    if n % 6:
        for y in (TOPM, TOPP, BOTP, BOTM): hole(X(n), y)
for y, t, c in [(TOPM, "- GND", RAILBLUE), (TOPP, "+ 5 V", (200, 40, 40)), (BOTP, "+ 3.3 V", (200, 40, 40)),
                (BOTM, "- GND", RAILBLUE)]:
    d.text(P(X(63) + 64, y), t, font=f12, fill=c, anchor="rm")
for k, y in rows.items(): d.text(P(X(0) - 12, y), k, font=f10, fill=(110, 110, 110), anchor="mm")
for n in (1, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60):
    d.text(P(X(n), Y0 + 160), str(n), font=f10, fill=(90, 90, 90), anchor="mm")


def dot(p, c, r=3):
    d.ellipse([P(p[0] - r, p[1] - r), P(p[0] + r, p[1] + r)], fill=c, outline=(60, 60, 60) if c == COL["STBY"] else c)


def wire(pts, c, w=3, ends=(True, True)):
    if c == COL["STBY"]:
        d.line([P(*p) for p in pts], fill=(120, 120, 120), width=(w + 2) * S, joint="curve")
    d.line([P(*p) for p in pts], fill=c, width=w * S, joint="curve")
    for p, e in zip((pts[0], pts[-1]), ends):
        if e: dot(p, c)


def vtext(x, y, text, color, font=f11, up=True):
    """Vertical label whose start is at (x, y), reading bottom-to-top, going up (or down if up=False)."""
    tw = int(d.textlength(text, font=font)) + 4 * S
    th = int(font.size * 1.3)
    t = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(t).text((2 * S, 0), text, font=font, fill=color)
    t = t.rotate(90, expand=True)
    px, py = int(x * S - th / 2), int(y * S - tw) if up else int(y * S)
    im.paste(t, (px, py), t)


def resistor(a, b, label):
    (x1, y1), (x2, y2) = a, b
    d.line([P(x1, y1), P(x2, y2)], fill=(120, 120, 120), width=2 * S)
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    box = [P(mx - 5, my - 11), P(mx + 5, my + 11)] if x1 == x2 else [P(mx - 13, my - 5), P(mx + 13, my + 5)]
    d.rounded_rectangle(box, radius=3 * S, fill=(232, 200, 140), outline=(133, 79, 11), width=S)
    if x1 == x2: d.text(P(mx + 8, my), label, font=f10, fill=(100, 60, 10), anchor="lm")
    else: d.text(P(mx, my - 8), label, font=f10, fill=(100, 60, 10), anchor="mb")


def led(a, k, col, dark, up=12):
    (x1, y1), (x2, y2) = a, k
    mx, my = (x1 + x2) / 2, min(y1, y2) - up
    d.line([P(x1, y1), P(mx - 4, my)], fill=(150, 150, 150), width=2 * S)
    d.line([P(x2, y2), P(mx + 4, my)], fill=(150, 150, 150), width=2 * S)
    d.ellipse([P(mx - 9, my - 9), P(mx + 9, my + 9)], fill=col, outline=dark, width=S)
    d.text(P(x1 - 3, y1 - 3), "+", font=f12, fill=(0, 0, 0), anchor="rb")
    for p in (a, k): dot(p, (90, 90, 90), 2.5)


def transistor(n):
    xs = [X(n), X(n + 1), X(n + 2)]; y = rows['h']
    for x in xs:
        d.line([P(x, y), P(x, y - 14)], fill=(150, 150, 150), width=2 * S)
        dot((x, y), (90, 90, 90), 2.5)
    d.chord([P(xs[0] - 8, y - 32), P(xs[2] + 8, y - 8)], 180, 360, fill=(40, 40, 40))
    d.rectangle([P(xs[0] - 8, y - 20), P(xs[2] + 8, y - 12)], fill=(40, 40, 40))
    for x, t in zip(xs, "EBC"): d.text(P(x, y - 16), t, font=f10, fill=(255, 255, 255), anchor="mm")


TOPY = 40   # where wires to the FRDM end (labels go up from here... drawn above the board)


def to_frdm(n, color, text, row='j'):
    wire([(X(n), rows[row]), (X(n), Y0 - 8)], color, ends=(True, False))
    d.line([P(X(n), Y0 - 8), P(X(n), Y0 - 18)], fill=color if color != COL["STBY"] else (120, 120, 120), width=3 * S)
    vtext(X(n), Y0 - 22, text, (40, 40, 40))


# ---------------- hazard LEDs (2 yellow): strips 2-13 ----------------
resistor((X(2), TOPP), (X(2), rows['j']), "220")
resistor((X(4), TOPP), (X(4), rows['j']), "220")
led((X(2), rows['h']), (X(6), rows['h']), (250, 199, 60), (133, 79, 11))
led((X(4), rows['g']), (X(6), rows['g']), (250, 199, 60), (133, 79, 11), up=4)
wire([(X(6), rows['f']), (X(10), rows['f'])], (150, 150, 150), 2)
transistor(8)
wire([(X(8), rows['j']), (X(8), TOPM)], COL["GND"])
resistor((X(9), rows['g']), (X(13), rows['g']), "1k")
to_frdm(13, COL["HAZ"], "HAZARD  J2 pin 8 (D11)")

# ---------------- stop LEDs (2 red): strips 17-28 ----------------
resistor((X(17), TOPP), (X(17), rows['j']), "220")
resistor((X(19), TOPP), (X(19), rows['j']), "220")
led((X(17), rows['h']), (X(21), rows['h']), (226, 75, 74), (121, 31, 31))
led((X(19), rows['g']), (X(21), rows['g']), (226, 75, 74), (121, 31, 31), up=4)
wire([(X(21), rows['f']), (X(25), rows['f'])], (150, 150, 150), 2)
transistor(23)
wire([(X(23), rows['j']), (X(23), TOPM)], COL["GND"])
resistor((X(24), rows['g']), (X(28), rows['g']), "1k")
to_frdm(28, COL["STOP"], "STOP  J2 pin 10 (D12)")

# ---------------- buzzer module: strips 33-35, bottom half ----------------
bx = [X(31), X(32), X(33)]
d.rounded_rectangle([P(bx[0] - 12, rows['e'] - 10), P(bx[2] + 12, rows['c'] + 4)], radius=4 * S,
                    fill=(30, 60, 140), outline=(20, 30, 80), width=S)
d.ellipse([P(X(32) - 9, rows['e'] - 6), P(X(32) + 9, rows['e'] + 12)], fill=(20, 20, 20))
d.text(P(X(32), rows['e'] - 18), "BUZZER", font=f10, fill=(20, 30, 80), anchor="mm")
for x, t in zip(bx, ("I/O", "VCC", "GND")):
    dot((x, rows['c']), (200, 200, 200), 2.5)
    d.text(P(x, rows['c'] - 6), t, font=f9, fill=(255, 255, 255), anchor="mb")
wire([(X(32), rows['a']), (X(32), BOTP)], COL["3V3"])
wire([(X(33), rows['a']), (X(33) + 6, BOTM)], COL["GND"])
wire([(X(31), rows['a']), (X(31), Y0 + 330)], COL["BUZ"], ends=(True, False))
vtext(X(31), Y0 + 334, "BUZZER I/O  J2 pin 12 (D13)", (40, 40, 40), up=False)

# ---------------- TB6612FNG: strips 42-49, control row h, power row d ----------------
c0 = 42
ctrl = ["PWMA", "AIN2", "AIN1", "STBY", "BIN1", "BIN2", "PWMB", "GND"]
powr = ["VM", "VCC", "GND", "AO1", "AO2", "BO2", "BO1", "GND"]
d.rounded_rectangle([P(X(c0) - 12, rows['h'] - 10), P(X(c0 + 7) + 12, rows['d'] + 10)], radius=4 * S,
                    fill=(150, 40, 140), outline=(80, 20, 80), width=S)
d.text(P(X(c0 + 7) + 16, rows['f'] + 8), "TB6612FNG", font=f11, fill=(150, 40, 140), anchor="lm")
for i, (t1, t2) in enumerate(zip(ctrl, powr)):
    x = X(c0 + i)
    dot((x, rows['h']), (230, 200, 80), 2.5); dot((x, rows['d']), (230, 200, 80), 2.5)
    vtext(x, rows['h'] + 6, t1, (255, 255, 255), font=f9, up=False)
    vtext(x, rows['d'] - 6, t2, (255, 255, 255), font=f9)

to_frdm(c0 + 0, COL["A"], "PWMA  J1 pin 12 (D5)")
to_frdm(c0 + 1, COL["A"], "AIN2  J1 pin 10 (D4)")
to_frdm(c0 + 2, COL["A"], "AIN1  J1 pin 6 (D2)")
to_frdm(c0 + 3, COL["STBY"], "STBY  J2 pin 4 (D9)")
to_frdm(c0 + 4, COL["B"], "BIN1  J1 pin 16 (D7)")
to_frdm(c0 + 5, COL["B"], "BIN2  J2 pin 2 (D8)")
to_frdm(c0 + 6, COL["B"], "PWMB  J1 pin 14 (D6)")
wire([(X(c0 + 7), rows['i']), (X(c0 + 7) + 8, TOPM)], COL["GND"])            # control-side GND -> top GND rail

wire([(X(c0 + 1), rows['b']), (X(c0 + 1), BOTP)], COL["3V3"])                  # VCC -> 3.3 V rail
wire([(X(c0 + 2), rows['b']), (X(c0 + 2) + 8, BOTM)], COL["GND"])              # GND -> bottom GND rail
wire([(X(c0 + 7), rows['b']), (X(c0 + 7) + 8, BOTM)], COL["GND"])

# battery: red into the VM strip, black into the bottom GND rail
BATY = Y0 + 470
d.rounded_rectangle([P(X(36), BATY), P(X(44) + 30, BATY + 50)], radius=6 * S, fill=(60, 60, 60))
d.text(P((X(36) + X(44) + 30) / 2, BATY + 25), "4 x AA  (6 V)", font=f12, fill=(255, 255, 255), anchor="mm")
wire([(X(42), BATY), (X(42), rows['a'])], (214, 40, 40), 4)
wire([(X(38), BATY), (X(38), BOTM)], (30, 30, 30), 4)
d.text(P((X(36) + X(44) + 30) / 2, BATY + 64), "RED -> VM strip only (tape it: BAT+)", font=f10, fill=(170, 20, 20), anchor="mm")
d.text(P((X(36) + X(44) + 30) / 2, BATY + 78), "BLACK -> GND rail", font=f10, fill=(30, 30, 30), anchor="mm")

# motors
for i, (name, cc) in enumerate((("LEFT motor (A)", (200, 120, 40)), ("RIGHT motor (B)", (40, 140, 200)))):
    xa, xb = X(c0 + 3 + 2 * i), X(c0 + 4 + 2 * i)
    mx = X(50) + 60 + 150 * i
    d.rounded_rectangle([P(mx - 40, BATY), P(mx + 40, BATY + 50)], radius=6 * S, fill=(235, 200, 40), outline=(120, 100, 20), width=S)
    d.text(P(mx, BATY + 25), name.split(" (")[0], font=f11, fill=(40, 40, 40), anchor="mm")
    d.text(P(mx, BATY + 62), name, font=f10, fill=(40, 40, 40), anchor="mm")
    la, lb = Y0 + 440 - 60 * i, Y0 + 425 - 60 * i
    wire([(xa, rows['a']), (xa, la), (mx - 10, la), (mx - 10, BATY)], cc, 3)
    wire([(xb, rows['b']), (xb, lb), (mx + 10, lb), (mx + 10, BATY)], cc, 3)

# power from J3 (left)
for y, c, t in [(TOPM, COL["GND"], "J3 pin 12  GND"), (TOPP, COL["5V"], "J3 pin 10  5 V"),
                (BOTP, COL["3V3"], "J3 pin 8  3.3 V"), (BOTM, COL["GND"], "J3 pin 14  GND")]:
    wire([(X(1), y), (X(0) - 40, y)], c, ends=(True, False))
    d.text(P(X(0) - 46, y), t, font=f11, fill=(40, 40, 40), anchor="rm")

# legend
lx, ly = 40, Y0 + 490
d.text(P(lx, ly - 10), "WIRE COLOURS", font=f13b, fill=(40, 40, 40))
items = [("5V", "red = 5 V"), ("3V3", "orange = 3.3 V"), ("GND", "black = GND"), ("A", "green = left motor (A)"),
         ("B", "blue = right motor (B)"), ("STBY", "white = STBY"), ("HAZ", "yellow = hazard LEDs"),
         ("STOP", "purple = stop LEDs"), ("BUZ", "grey = buzzer")]
for i, (k, t) in enumerate(items):
    x, y = lx + 170 * (i // 5), ly + 14 + 20 * (i % 5)
    wire([(x, y), (x + 26, y)], COL[k], 4)
    d.text(P(x + 34, y), t, font=f11, fill=(40, 40, 40), anchor="lm")
d.text(P(780, 815), "Only the STRIP NUMBERS matter. If your TB6612 board has a different pin order, keep each wire on the strip of its printed name.   "
       "2N2222 flat face towards you: E B C.   Long LED leg (+) = resistor side.", font=f10, fill=(90, 90, 90), anchor="mm")
d.text(P(780, 22), "ResQBelt car - everything on one 840-point breadboard (FRDM #2)", font=F(16, True), fill=(30, 30, 30), anchor="mm")
out = ROOT / "hardware" / "car_full_breadboard.png"
im.save(out)
print("saved", out.relative_to(ROOT))
