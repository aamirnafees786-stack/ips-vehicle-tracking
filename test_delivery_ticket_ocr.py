from pathlib import Path
import unittest

class DeliveryTicketOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name("app_postgres.py").read_text(encoding="utf-8")

    def test_delivery_camera_gallery_and_editable_ocr_fields_exist(self):
        for token in ('id="deliveryTicketPhoto"', 'id="deliveryTicketOcrText"',
                      'id="deliveryTicketParsedText"', 'function readDeliveryTicketDocument()'):
            self.assertIn(token, self.source)

    def test_delivery_ocr_supports_english_arabic_and_image_enhancement(self):
        self.assertIn('Tesseract.recognize(variants[i],"eng+ara"', self.source)
        self.assertIn("function deliveryOcrCanvasVariants(file)", self.source)
        self.assertIn("getImageData(0,0,w,h)", self.source)

    def test_delivery_ocr_is_read_only_for_existing_vehicle(self):
        start = self.source.index("function readDeliveryTicketDocument()")
        end = self.source.index("</script>", start)
        code = self.source[start:end]
        self.assertIn("deliveryTicketParsedText", code)
        self.assertNotIn('fetch(', code)
        self.assertNotIn('name="ticket_number"', self.source[self.source.index('id="deliveryTicketOcrPanel"'):self.source.index('<h3>Vehicle Details</h3>', self.source.index('id="deliveryTicketOcrPanel"'))])

    def test_existing_barcode_delivery_scanner_is_preserved(self):
        self.assertIn("function startDeliveryScanner()", self.source)
        self.assertIn('action="/scan_lookup"', self.source)
        self.assertIn("CONFIRM VEHICLE DELIVERY", self.source)

if __name__ == "__main__":
    unittest.main()
