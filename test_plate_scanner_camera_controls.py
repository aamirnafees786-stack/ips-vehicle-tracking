import unittest
from pathlib import Path

class PlateScannerCameraControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name("app_postgres.py").read_text(encoding="utf-8")

    def test_live_plate_frame_guide_exists(self):
        self.assertIn("plate-guide", self.source)
        self.assertIn("CENTRE NUMBER PLATE HERE", self.source)

    def test_manual_zoom_and_torch_controls_exist(self):
        self.assertIn('id="plateZoom"', self.source)
        self.assertIn("async function setPlateZoom", self.source)
        self.assertIn("async function togglePlateTorch", self.source)

    def test_camera_requests_higher_resolution_and_continuous_focus(self):
        self.assertIn("width:{ideal:1920},height:{ideal:1080}", self.source)
        self.assertIn('focusMode:"continuous"', self.source)

    def test_unknown_region_is_not_silently_guessed(self):
        self.assertIn("Region not detected: select Country / Emirate manually", self.source)

    def test_manual_zoom_used_for_software_crop(self):
        self.assertIn("plateManualZoom", self.source)
        self.assertIn("startZoom * 1.5", self.source)

if __name__ == "__main__":
    unittest.main()
