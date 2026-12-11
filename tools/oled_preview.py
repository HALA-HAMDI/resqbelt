#!/usr/bin/env python3
"""Draws the in-car OLED screens of FRDM #2 on the PC, with the SAME C code as the firmware
(firmware/frdm2_vehicle_gw/source/rq_hmi_draw.c, compiled here with gcc), and saves them as pictures.

  python tools/oled_preview.py            -> results/oled/*.png + results/oled/all_screens.png
Needs gcc (on Windows: skip it, the pictures are in the repo) and Pillow.
"""
import ctypes, pathlib, subprocess, sys, tempfile
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P

SRC = ROOT / "firmware" / "frdm2_vehicle_gw" / "source" / "rq_hmi_draw.c"
W, H = 128, 64


class View(ctypes.Structure):
    _fields_ = [("phase", ctypes.c_uint8), ("reason", ctypes.c_uint8), ("speed_x10", ctypes.c_uint16),
                ("set_x10", ctypes.c_uint16), ("wheel_rpm", ctypes.c_uint16), ("phase_ms", ctypes.c_uint32),
                ("synced", ctypes.c_bool), ("failsafe", ctypes.c_bool), ("laptop", ctypes.c_bool)]


def load():
    out = pathlib.Path(tempfile.gettempdir()) / "rq_hmi_draw.so"
    subprocess.run(["gcc", "-std=gnu11", "-O1", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror",
                    f"-I{ROOT / 'shared' / 'generated'}", f"-I{SRC.parent}", str(SRC), "-o", str(out)], check=True)
    lib = ctypes.CDLL(str(out))
    lib.rq_hmi_render.argtypes = [ctypes.c_char_p, ctypes.POINTER(View)]
    return lib


def render(lib, **kw):
    fb = ctypes.create_string_buffer(W * H // 8)
    v = View(**{"synced": True, "wheel_rpm": 0, **kw})
    lib.rq_hmi_render(fb, ctypes.byref(v))
    return fb.raw


def to_image(fb, scale=4):
    from PIL import Image
    img = Image.new("RGB", (W, H), (8, 12, 40))
    px = img.load()
    for y in range(H):
        for x in range(W):
            if fb[(y // 8) * W + x] >> (y % 8) & 1: px[x, y] = (150, 215, 255)
    return img.resize((W * scale, H * scale), Image.NEAREST)


SCREENS = {
    "1_boot":      dict(synced=False),
    "2_driving":   dict(phase=P.MrmPhase.NONE, speed_x10=400, set_x10=400, wheel_rpm=118),
    "3_warn":      dict(phase=P.MrmPhase.WARN, reason=P.MrmReason.MEDICAL_ALERT, speed_x10=400, phase_ms=1300),
    "4_decel":     dict(phase=P.MrmPhase.DECEL, reason=P.MrmReason.UNRESPONSIVE, speed_x10=230),
    "5_ecall":     dict(phase=P.MrmPhase.ECALL, reason=P.MrmReason.UNRESPONSIVE),
    "6_failsafe":  dict(phase=P.MrmPhase.NONE, failsafe=True, speed_x10=180),
}


def main():
    from PIL import Image, ImageDraw
    lib = load()
    out = ROOT / "results" / "oled"; out.mkdir(parents=True, exist_ok=True)
    imgs = []
    for name, kw in SCREENS.items():
        im = to_image(render(lib, **kw)); im.save(out / f"{name}.png"); imgs.append((name, im))
    sheet = Image.new("RGB", (2 * (W * 4 + 20) + 20, 3 * (H * 4 + 44) + 10), (30, 30, 30))
    d = ImageDraw.Draw(sheet)
    for i, (name, im) in enumerate(imgs):
        x, y = 20 + (i % 2) * (W * 4 + 20), 10 + (i // 2) * (H * 4 + 44)
        d.text((x, y), name, fill=(230, 230, 230)); sheet.paste(im, (x, y + 18))
    sheet.save(out / "all_screens.png")
    print(f"saved {len(imgs)} screens in {out}")


if __name__ == "__main__":
    main()
