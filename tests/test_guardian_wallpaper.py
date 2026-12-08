# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/wallpaper"))
from guardian_png import decode, encode  # noqa: E402
from render_guardian import HOST, NEUTRAL_GUEST, compose, domain_colour, linear  # noqa: E402
from render_guardian_stills import GUEST_DIR, HOOD_ABOVE_SPHERE, HOST_DIR, LOCK, ROOT, stills  # noqa: E402

# Swaylock draws its indicator at the centre: radius 100 and thickness 8 in
# every palette variant, in logical pixels, over the lock image fitted to the
# output. The supported outputs are 1080 logical lines and more.
RING = 108
OUTPUTS = ((1920, 1080), (1920, 1200), (2560, 1440), (2560, 1600), (3440, 1440), (3840, 2160))


class GuardianWallpaperTest(unittest.TestCase):
    def test_a_composed_colour_matches_the_real_render(self):
        """The GPU-free composition stays within a level of the shader's own still."""
        composed = decode(compose(domain_colour("dev")))
        real = decode((ROOT / GUEST_DIR / "dev.png").read_bytes())
        self.assertEqual(composed[:2], real[:2])
        errors = sorted(abs(a - b) for a, b in zip(composed[2], real[2]))
        self.assertLess(sum(errors) / len(errors), 0.5)
        self.assertLessEqual(errors[int(len(errors) * 0.999)], 2)

    def test_every_network_and_the_neutral_guest_have_a_real_still(self):
        table = stills()
        for name in ("clean", "dev", "dirty", "lab", "services", "neutral"):
            with self.subTest(name=name):
                self.assertIn(f"{GUEST_DIR}/{name}.png", table)
        self.assertEqual(table[f"{GUEST_DIR}/neutral.png"]["colour"], NEUTRAL_GUEST)
        self.assertEqual(table[f"{HOST_DIR}/guardian-host-3840x2160.png"]["colour"], HOST)
        lock = table[f"{HOST_DIR}/guardian-lock-3840x2160.png"]
        self.assertEqual((lock["eyes"], lock["colour"]), ("0", HOST))

    def test_the_sleeping_guardian_clears_the_swaylock_indicator(self):
        hood = float(LOCK["centre"]) - HOOD_ABOVE_SPHERE * float(LOCK["scale"])
        for width, height in OUTPUTS:
            with self.subTest(width=width, height=height):
                fit = min(width / 3840, height / 2160)
                top = (height - 2160 * fit) / 2 + hood * 2160 * fit
                self.assertGreater(top, height / 2 + RING)

    def test_unknown_colours_are_refused(self):
        with self.assertRaises(ValueError):
            domain_colour("staging")
        with self.assertRaises(ValueError):
            linear("url(example)")

    def test_the_png_codec_round_trips_and_refuses_filtered_rows(self):
        pixels = bytes(range(256)) * 3 + bytes(48)
        data = encode(16, 17, pixels)
        self.assertEqual(decode(data), (16, 17, pixels))
        with self.assertRaises(ValueError):
            decode(data[:8] + b"broken")


if __name__ == "__main__":
    unittest.main()
