import unittest
from ips_db_config import database_settings, staging_database_settings


class DatabaseConfigurationTests(unittest.TestCase):
    def staging_env(self, **overrides):
        env = {
            "IPS_DATABASE_TARGET": "staging",
            "IPS_STAGING_PROJECT_REF": "stagingref123",
            "SUPABASE_DB_HOST": "aws-1-ap-northeast-1.pooler.supabase.com",
            "SUPABASE_DB_PORT": "5432",
            "SUPABASE_DB_NAME": "postgres",
            "SUPABASE_DB_USER": "postgres.stagingref123",
            "SUPABASE_DB_PASSWORD": "test-only-password",
        }
        env.update(overrides)
        return env

    def test_staging_uses_only_explicit_environment_values(self):
        settings = database_settings(self.staging_env())
        self.assertEqual(settings["host"], "aws-1-ap-northeast-1.pooler.supabase.com")
        self.assertEqual(settings["user"], "postgres.stagingref123")
        self.assertEqual(settings["dbname"], "postgres")
        self.assertEqual(settings["password"], "test-only-password")

    def test_staging_requires_explicit_project_ref_and_matching_username(self):
        with self.assertRaisesRegex(RuntimeError, "IPS_STAGING_PROJECT_REF"):
            database_settings(self.staging_env(IPS_STAGING_PROJECT_REF=""))
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            database_settings(self.staging_env(SUPABASE_DB_USER="postgres.otherref"))

    def test_known_production_user_is_rejected_in_staging_mode(self):
        with self.assertRaisesRegex(RuntimeError, "known production project"):
            database_settings(self.staging_env(
                IPS_STAGING_PROJECT_REF="tzjbmtqodhoesivqnldq",
                SUPABASE_DB_USER="postgres.tzjbmtqodhoesivqnldq",
            ))

    def test_missing_target_or_connection_values_fail_closed(self):
        with self.assertRaisesRegex(RuntimeError, "IPS_DATABASE_TARGET"):
            database_settings({})
        with self.assertRaisesRegex(RuntimeError, "SUPABASE_DB_HOST"):
            database_settings(self.staging_env(SUPABASE_DB_HOST=""))

    def test_invalid_port_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "must be an integer"):
            database_settings(self.staging_env(SUPABASE_DB_PORT="not-a-port"))

    def test_production_requires_explicit_allow_flag(self):
        env = self.staging_env(IPS_DATABASE_TARGET="production")
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            database_settings(env)
        env["IPS_ALLOW_PRODUCTION_DATABASE"] = "YES"
        settings = database_settings(env)
        self.assertEqual(settings["user"], "postgres.stagingref123")

    def test_staging_only_migration_helper_rejects_production(self):
        env = self.staging_env(IPS_DATABASE_TARGET="production", IPS_ALLOW_PRODUCTION_DATABASE="YES")
        with self.assertRaisesRegex(RuntimeError, "staging-only"):
            staging_database_settings(env)


if __name__ == "__main__":
    unittest.main()
