# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/wallpaper"))
from render_guardian import ARTWORK, SVG, domain_colour, render


class GuardianWallpaperTest(unittest.TestCase):
    def artwork(self, document):
        return list(ET.fromstring(document).find(f"{{{SVG}}}g"))

    def test_domain_recolours_sphere_and_guide_only(self):
        original = list(ET.fromstring(ARTWORK.read_bytes()))
        for domain in ("clean", "dev", "dirty", "lab", "services", "host"):
            with self.subTest(domain=domain):
                colour = domain_colour(domain)
                derived = self.artwork(render(colour, 1920, 1080))
                self.assertEqual(derived[0].get("stroke"), colour)
                self.assertEqual(derived[3].get("fill"), colour)
                for index in (1, 2, 4, 5, 6, 7):
                    self.assertEqual(derived[index].attrib, original[index].attrib)

    def test_aspect_ratio_is_preserved_and_sleep_only_changes_expression(self):
        host = domain_colour("host")
        normal = render(host, 3440, 1440)
        self.assertEqual(normal, render(host, 3440, 1440))
        statics = self.artwork(normal)
        asleep = self.artwork(render(host, 3440, 1440, sleeping=True))
        self.assertNotEqual(asleep[2].attrib, statics[2].attrib)
        self.assertEqual(asleep[3].get("fill-opacity"), ".65")
        for index in (0, 1, 4, 5, 6, 7):
            self.assertEqual(asleep[index].attrib, statics[index].attrib)

    def test_sway_guardian_clears_the_centered_authentication_ring(self):
        canvas = ET.fromstring(render(domain_colour("host"), 3840, 2160, sway_lock=True))
        group = canvas.find(f"{{{SVG}}}g")
        top = float(group.attrib["transform"].split()[1].removesuffix(")"))
        scale = float(group.attrib["transform"].rsplit("(", 1)[-1].removesuffix(")"))
        # The construction circle's lower edge, including its half stroke.
        lower = top + scale * 193.35
        for width, height in ((800, 600), (1280, 720), (3440, 1440), (1080, 1920)):
            with self.subTest(width=width, height=height):
                fit = min(width / 3840, height / 2160)
                offset = (height - 2160 * fit) / 2
                self.assertLess(offset + lower * fit, height / 2 - 108)

    def test_unknown_colour_and_bad_geometry_are_rejected(self):
        with self.assertRaises(ValueError):
            domain_colour("staging")
        with self.assertRaises(ValueError):
            render("url(example)", 1920, 1080)
        with self.assertRaises(ValueError):
            render("#a2c6b0", 0, 1080)
