#!/usr/bin/env python3
"""Controller test: shows what pygame/SDL reads from every wheel / gamepad, so we can see which Windows input driver
works with the steering wheel. Run it once per mode and turn the wheel + press buttons while it runs (15 s):

  python tools/joy_test.py --mode winmm      (Windows joystick interface, like joy.cpl: the simulator's default)
  python tools/joy_test.py                    (mode default = pygame/SDL)
  python tools/joy_test.py --mode norawinput
  python tools/joy_test.py --mode nohidapi
  python tools/joy_test.py --mode dinput

It prints only CHANGES: "axis 0 -> -0.85", "button 3 down", "hat 0 -> (0, 1)".
"""
import argparse, os, sys, time

MODES = {
    "winmm":      {},
    "default":    {},
    "norawinput": {"SDL_JOYSTICK_RAWINPUT": "0"},
    "nohidapi":   {"SDL_JOYSTICK_HIDAPI": "0"},
    "dinput":     {"SDL_JOYSTICK_RAWINPUT": "0", "SDL_JOYSTICK_HIDAPI": "0", "SDL_XINPUT_ENABLED": "0"},
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=MODES, default="default")
    ap.add_argument("--seconds", type=float, default=15)
    a = ap.parse_args()
    os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"          # read the wheel even if this window is not in front
    os.environ.update(MODES[a.mode])
    import pygame
    if a.mode == "winmm":
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from sim.winjoy import list_joysticks
        devs = list_joysticks()
        print(f"\nmode winmm: {len(devs)} device(s)")
        for i, js in enumerate(devs):
            print(f"  [{i}] {js.get_name()}  axes {js.get_numaxes()}  buttons {js.get_numbuttons()}  hats {js.get_numhats()}")
        if not devs: print("  no device (only works on Windows)"); return
        return watch(devs, a.seconds, update=True)
    pygame.init()
    pygame.display.set_mode((420, 120)); pygame.display.set_caption(f"joy_test - {a.mode} - turn the wheel!")
    n = pygame.joystick.get_count()
    print(f"\nmode {a.mode}: {n} device(s)")
    devs = []
    for i in range(n):
        js = pygame.joystick.Joystick(i); js.init(); devs.append(js)
        print(f"  [{i}] {js.get_name()!r}  axes {js.get_numaxes()}  buttons {js.get_numbuttons()}  hats {js.get_numhats()}  guid {js.get_guid()}")
    if not n:
        print("  no device: is the wheel plugged in (PC mode)?"); return
    return watch(devs, a.seconds, pump=pygame.event.get, quit=pygame.quit)


def watch(devs, seconds, update=False, pump=None, quit=None):
    n = len(devs)
    print(f"\nturn the wheel left and right, press some buttons, use the hat ({seconds:.0f} s)...\n")
    prev = {}
    moved = {i: set() for i in range(n)}
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        try:
            if pump: pump()
        except Exception:                                              # same pygame bug as in the simulator: ignore
            pass
        for i, js in enumerate(devs):
            if update: js.update()
            st = ([round(js.get_axis(k), 2) for k in range(js.get_numaxes())],
                  [js.get_button(k) for k in range(js.get_numbuttons())],
                  [js.get_hat(k) for k in range(js.get_numhats())])
            if i in prev:
                pa, pb, ph = prev[i]
                for k, (x, y) in enumerate(zip(pa, st[0])):
                    if abs(x - y) >= 0.05: print(f"  dev {i} axis {k} -> {y:+.2f}"); moved[i].add(f"axis {k}")
                for k, (x, y) in enumerate(zip(pb, st[1])):
                    if x != y: print(f"  dev {i} button {k} {'down' if y else 'up'}"); moved[i].add(f"button {k}")
                for k, (x, y) in enumerate(zip(ph, st[2])):
                    if x != y: print(f"  dev {i} hat {k} -> {y}"); moved[i].add(f"hat {k}")
            prev[i] = st
        time.sleep(0.03)
    print("\nsummary:")
    for i, js in enumerate(devs):
        print(f"  [{i}] {js.get_name()!r}: " + (", ".join(sorted(moved[i])) if moved[i] else "NOTHING changed"))
    if quit: quit()


if __name__ == "__main__":
    sys.exit(main())
