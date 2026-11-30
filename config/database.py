"""PostgreSQL local ou URL de conexão fornecida pelo Neon."""
from django.core.exceptions import ImproperlyConfigured
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict


def database_config(environ):
    url = environ.get("DATABASE_URL", "").strip()
    if not url:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": environ.get("POSTGRES_DB", "csguess"),
            "USER": environ["POSTGRES_USER"],
            "PASSWORD": environ["POSTGRES_PASSWORD"],
            "HOST": environ.get("DB_HOST", environ.get("POSTGRES_HOST", "127.0.0.1")),
            "PORT": environ.get("DB_PORT", environ.get("POSTGRES_PORT", "5434")),
        }
    try:
        if not url.startswith(("postgres://", "postgresql://")):
            raise ValueError
        params = conninfo_to_dict(url)
        if not params.get("host") or not params.get("dbname"):
            raise ValueError
    except (ProgrammingError, ValueError):
        raise ImproperlyConfigured("DATABASE_URL deve ser uma URL PostgreSQL com host e banco.") from None
    result = {"ENGINE": "django.db.backends.postgresql", "CONN_MAX_AGE": 60,
              "CONN_HEALTH_CHECKS": True, "DISABLE_SERVER_SIDE_CURSORS": True}
    for libpq, django in (("dbname", "NAME"), ("user", "USER"), ("password", "PASSWORD"),
                          ("host", "HOST"), ("port", "PORT")):
        result[django] = params.pop(libpq, "")
    params.setdefault("sslmode", "require")
    params.setdefault("connect_timeout", "10")
    if environ.get("RENDER") == "true" and params["sslmode"] not in ("require", "verify-ca", "verify-full"):
        raise ImproperlyConfigured("A conexão PostgreSQL no Render exige SSL.")
    result["OPTIONS"] = params
    return result
