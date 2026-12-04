from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from unaufhaltsam_youtube.screen_vision import observe


class ScreenVisionTrackingTests(unittest.TestCase):
    def test_center_only_and_full_observer_agree_on_visual_motion(self):
        centers = [[120, 420], [240, 420]]
        with TemporaryDirectory() as folder:
            filename = str(Path(folder) / "screen.png")
            image = Image.new("RGB", (480, 720), "black")
            draw = ImageDraw.Draw(image)
            draw.rectangle((83, 383, 157, 457), fill="white")
            draw.rectangle((203, 383, 277, 457), fill="white")
            # Visible dark logos occupy the center but leave the card rails intact.
            draw.rectangle((94, 400, 146, 440), fill="black")
            draw.rectangle((214, 400, 266, 440), fill="black")
            image.save(filename)
            static = observe(filename, centers, track_only=True)
            self.assertEqual(static, {"white_ratios": [1.0, 1.0]})
            self.assertEqual(observe(filename, centers)["white_ratios"], static["white_ratios"])
            draw.rectangle((203, 383, 277, 457), fill="black")
            image.save(filename)
            moving = observe(filename, centers, track_only=True)
            self.assertEqual(moving, {"white_ratios": [1.0, 0.0]})
            self.assertEqual(observe(filename, centers)["white_ratios"], moving["white_ratios"])
