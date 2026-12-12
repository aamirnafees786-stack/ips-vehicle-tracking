"""Fail-closed Supabase connection configuration for IPS.

All connection coordinates are supplied by environment variables. The only
embedded project identifier is a deny-list guard for the historical production
Supabase user; it is never used to create a connection.
"""
import os

# Safety deny-list only. Never used as a connection default.
_KNOWN_PRODUCTION_DB_USER = "postgres.tzjbmtqodhoesivqnldq"


def database_settings(environ=None):
    env = os.environ if environ is None else environ
    target = str(env.get("IPS_DATABASE_TARGET", "")).strip().lower()
    if target not in {"staging", "production"}:
        raise RuntimeError(
            "IPS_DATABASE_TARGET must be explicitly set to 'staging' or 'production'."
        )

    names = (
        "SUPABASE_DB_HOST",
        "SUPABASE_DB_PORT",
        "SUPABASE_DB_NAME",
        "SUPABASE_DB_USER",
        "SUPABASE_DB_PASSWORD",
    )
    missing = [name for name in names if not str(env.get(name, "")).strip()]
    if missing:
        raise RuntimeError("Missing required database environment variables: " + ", ".join(missing))

    host = str(env["SUPABASE_DB_HOST"]).strip()
    user = str(env["SUPABASE_DB_USER"]).strip()
    dbname = str(env["SUPABASE_DB_NAME"]).strip()
    password = str(env["SUPABASE_DB_PASSWORD"])
    try:
        port = int(str(env["SUPABASE_DB_PORT"]).strip())
    except ValueError as exc:
        raise RuntimeError("SUPABASE_DB_PORT must be an integer.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("SUPABASE_DB_PORT must be between 1 and 65535.")

    if target == "staging":
        project_ref = str(env.get("IPS_STAGING_PROJECT_REF", "")).strip()
        if not project_ref:
            raise RuntimeError("IPS_STAGING_PROJECT_REF is required for staging connections.")
        if user != f"postgres.{project_ref}":
            raise RuntimeError("SUPABASE_DB_USER does not match IPS_STAGING_PROJECT_REF.")
        if user == _KNOWN_PRODUCTION_DB_USER:
            raise RuntimeError("Refusing staging connection: configured project is the known production project.")
    else:
        if str(env.get("IPS_ALLOW_PRODUCTION_DATABASE", "")).strip() != "YES":
            raise RuntimeError(
                "Production DB access is blocked unless IPS_ALLOW_PRODUCTION_DATABASE=YES is explicitly set."
            )

    return {
        "host": host,
        "port": port,
        "dbname": dbname,
        "user": user,
        "password": password,
        "sslmode": "require",
        "connect_timeout": 10,
    }


def staging_database_settings(environ=None):
    """Return settings only for an explicitly selected, separate staging project."""
    env = os.environ if environ is None else environ
    if str(env.get("IPS_DATABASE_TARGET", "")).strip().lower() != "staging":
        raise RuntimeError("This operation is staging-only; set IPS_DATABASE_TARGET=staging.")
    return database_settings(env)
