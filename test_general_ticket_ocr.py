from pathlib import Path
import unittest


class GeneralTicketOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name("app_postgres.py").read_text(encoding="utf-8")

    def test_general_photo_upload_and_full_text_area_exist(self):
        self.assertIn('id="receiveTicketPhoto"', self.source)
        self.assertIn('id="receiveTicketOcrText"', self.source)
        self.assertIn("function readTicketDocument()", self.source)

    def test_english_arabic_and_image_enhancement_are_used(self):
        self.assertIn('Tesseract.recognize(variants[i],"eng+ara"', self.source)
        self.assertIn("function ipsOcrCanvasVariants(file)", self.source)
        self.assertIn("getImageData(0,0,w,h)", self.source)

    def test_vehicle_fields_are_conservatively_parsed(self):
        for field in ("ticket_number", "plate_number", "plate_code", "guest_name",
                      "room_number", "emirate", "car_type", "color", "parking_location"):
            self.assertIn(f'ipsOcrSet("{field}"', self.source)
        self.assertIn("Please verify every field against the original ticket.", self.source)

    def test_receiving_plate_ocr_uses_enhanced_variants(self):
        self.assertIn("const variants = await ipsOcrCanvasVariants(file);", self.source)
        self.assertIn('Tesseract.recognize(variants[i], "eng+ara"', self.source)


if __name__ == "__main__":
    unittest.main()
