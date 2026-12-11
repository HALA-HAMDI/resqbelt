"""Step 6b: the in-car OLED screens, drawn on the PC with the firmware's own C code (rq_hmi_draw.c)."""
import shutil, sys, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P

pytestmark = pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc to compile the firmware drawing code")


@pytest.fixture(scope="module")
def lib():
    from tools.oled_preview import load
    return load()


def lit(fb, x0=0, y0=0, x1=128, y1=64):
    return sum(fb[(y // 8) * 128 + x] >> (y % 8) & 1 for y in range(y0, y1) for x in range(x0, x1))


def test_every_screen_draws_something(lib):
    from tools.oled_preview import render, SCREENS
    for name, kw in SCREENS.items():
        fb = render(lib, **kw)
        assert 200 < lit(fb) < 8000, name


def test_warn_screen_is_white_and_counts_down(lib):
    from tools.oled_preview import render
    a = render(lib, phase=P.MrmPhase.WARN, reason=P.MrmReason.MEDICAL_ALERT, phase_ms=0)
    b = render(lib, phase=P.MrmPhase.WARN, reason=P.MrmReason.MEDICAL_ALERT, phase_ms=3000)
    assert lit(a) > 4000                                     # mostly white: impossible to miss
    assert lit(a, 0, 49, 128, 53) < lit(b, 0, 49, 128, 53)   # countdown bar shrinks (black bar on white)


def test_speed_changes_the_driving_screen(lib):
    from tools.oled_preview import render
    a = render(lib, phase=P.MrmPhase.NONE, speed_x10=400, set_x10=400)
    b = render(lib, phase=P.MrmPhase.NONE, speed_x10=1200, set_x10=400)
    assert a != b
    c = render(lib, phase=P.MrmPhase.NONE, speed_x10=400, set_x10=400, wheel_rpm=0xFFFF)
    assert c != a                                            # "NO WHEEL SENSOR" instead of the rpm
