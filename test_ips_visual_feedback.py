from pathlib import Path
import unittest


class IPSVisualFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(__file__).with_name('app_postgres.py').read_text(encoding='utf-8')

    def test_dashboard_has_ips_depth_visual_layer(self):
        self.assertIn('IPS PROFESSIONAL DEPTH + CLEAR SELECTION LAYER V2', self.source)
        self.assertIn('.stat:hover', self.source)
        self.assertIn('.brand-header:after', self.source)

    def test_selected_fields_use_blue_and_green_indication(self):
        self.assertIn('input.ips-selected-field,select.ips-selected-field,textarea.ips-selected-field', self.source)
        self.assertIn('inset 3px 0 0 var(--ips-green)', self.source)
        self.assertIn("field.classList.toggle('ips-selected-field',hasValue)", self.source)

    def test_form_processing_feedback_excludes_login_ajax_flow(self):
        self.assertIn('button.ips-processing:before', self.source)
        self.assertIn("form.id==='loginForm'", self.source)
        self.assertIn("button.textContent='Processing...'", self.source)


if __name__ == '__main__':
    unittest.main()
