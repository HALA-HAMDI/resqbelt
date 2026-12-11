#!/usr/bin/env python3
"""Last-resort wheel test: read the wheel's RAW USB (HID) reports, bypassing pygame, SDL and winmm.
Needs:  pip install hidapi

  python tools/hid_dump.py            (lists HID game devices, then dumps the wheel's reports for 15 s)

While it runs, turn the wheel slowly left and right, then press one button at a time. It prints a report only when it
changes, and at the end which byte positions changed: from that the simulator can decode the wheel itself.
"""
import argparse, sys, time

WHEEL_VID, WHEEL_PID = 0x2563, 0x0523          # the Discovery wheel (ShanWan), as seen by joy_test.py


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vid", type=lambda x: int(x, 16), default=WHEEL_VID)
    ap.add_argument("--pid", type=lambda x: int(x, 16), default=WHEEL_PID)
    ap.add_argument("--seconds", type=float, default=15)
    a = ap.parse_args()
    try:
        import hid
    except ImportError:
        print("first:  pip install hidapi"); return 1
    print("HID game devices:")
    for d in hid.enumerate():
        if d.get("usage_page") == 1 and d.get("usage") in (4, 5, 8):          # joystick / gamepad / multi-axis
            print(f"  {d['vendor_id']:04X}:{d['product_id']:04X}  {d.get('product_string')!r}  usage {d.get('usage')}  path {d['path']!r}")
    paths = [d["path"] for d in hid.enumerate(a.vid, a.pid)]
    if not paths:
        print(f"\nno device {a.vid:04X}:{a.pid:04X}: is the wheel plugged in?"); return 1
    h = None
    for p in paths:
        try:
            h = hid.device(); h.open_path(p); break
        except OSError as e:
            print(f"  cannot open {p!r}: {e}"); h = None
    if h is None:
        print("\nthe wheel cannot be opened: another program is using it (close joy.cpl / Contrôleurs de jeu)"); return 1
    h.set_nonblocking(True)
    print(f"\nreading {a.vid:04X}:{a.pid:04X} for {a.seconds:.0f} s - turn the wheel, press buttons...\n")
    last, changed, n = None, set(), 0
    t_end = time.monotonic() + a.seconds
    while time.monotonic() < t_end:
        r = h.read(64)
        if r:
            n += 1
            if r != last:
                if last is not None:
                    changed |= {i for i, (x, y) in enumerate(zip(last, r)) if x != y}
                print("  " + " ".join(f"{b:02X}" for b in r))
                last = r
        else:
            time.sleep(0.005)
    h.close()
    print(f"\n{n} reports received; byte positions that changed: {sorted(changed) or 'NONE'}")
    if n == 0:
        print("no reports at all: the wheel sends nothing to this program (another program holds it, or wrong mode)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
