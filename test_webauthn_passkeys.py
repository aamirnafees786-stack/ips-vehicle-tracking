from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrate_webauthn_passkeys.py").read_text(encoding="utf-8")
BOOTSTRAP = (ROOT / "setup_staging_schema.py").read_text(encoding="utf-8")
REQUIREMENTS = (ROOT / "requirements.txt").read_text(encoding="utf-8")


class WebAuthnPasskeyTests(unittest.TestCase):
    def test_exact_https_render_origin_is_bound_to_rp_id(self):
        self.assertIn('"ips-vehicle-tracking.onrender.com"', APP)
        self.assertIn('"https://ips-vehicle-tracking.onrender.com"', APP)
        self.assertIn('_is_hosted_https = (', APP)
        self.assertIn('_origin_parts.scheme == "https"', APP)
        self.assertIn('WEBAUTHN_RP_ID == "localhost"', APP)
        self.assertIn('_origin_parts.hostname == "localhost"', APP)
        self.assertIn('_origin_parts.hostname == WEBAUTHN_RP_ID', APP)
        self.assertIn('expected_origin=WEBAUTHN_ORIGIN', APP)
        self.assertIn('expected_rp_id=WEBAUTHN_RP_ID', APP)

    def test_passkey_verification_requires_user_verification_and_one_time_challenge(self):
        self.assertIn('require_user_verification=True', APP)
        self.assertIn('consumed_at IS NULL AND expires_at > NOW()', APP)
        self.assertIn('SET consumed_at=NOW()', APP)
        self.assertIn('base64url_to_bytes(returned_handle)', APP)
        self.assertIn('ips_webauthn_user_handles', APP)
        self.assertIn('secrets.token_bytes(32)', APP)

    def test_enrollment_requires_authenticated_session_and_password_confirmation(self):
        self.assertIn('if not session.get("user")', APP)
        self.assertIn('check_password_hash(user["password"], password)', APP)
        self.assertIn('@app.route("/security/passkeys", methods=["GET"])', APP)
        self.assertIn('@app.route("/security/passkeys/revoke/<int:credential_id>", methods=["POST"])', APP)

    def test_password_login_remains_and_passkey_audit_is_present(self):
        self.assertIn('name="password" type="password"', APP)
        self.assertIn('Login with Password', APP)
        self.assertIn('passkey_registered', APP)
        self.assertIn('passkey_revoked', APP)
        self.assertIn('passkey_login', APP)

    def test_private_staging_migration_is_included_and_library_pinned(self):
        self.assertIn('IPS_DATABASE_TARGET', MIGRATION)
        self.assertIn('staging_database_settings()', MIGRATION)
        self.assertIn('ENABLE ROW LEVEL SECURITY', MIGRATION)
        self.assertIn('ips_webauthn_user_handles', MIGRATION)
        self.assertIn('credential_id BYTEA NOT NULL UNIQUE', MIGRATION)
        self.assertIn('public_key BYTEA NOT NULL', MIGRATION)
        self.assertNotIn('private_key', MIGRATION.lower())
        self.assertIn('REVOKE ALL ON TABLE public.ips_webauthn_credentials FROM anon, authenticated', MIGRATION)
        self.assertIn('migrate_webauthn_passkeys.py', BOOTSTRAP)
        self.assertIn('webauthn==3.0.1', REQUIREMENTS)


if __name__ == "__main__":
    unittest.main()
