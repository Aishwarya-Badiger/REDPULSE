import os
from urllib.parse import quote_plus
from dotenv import load_dotenv
load_dotenv(override=False)

class Config:
    # Database Configuration (Supports local MySQL / MariaDB and Cloud Managed MySQL / RDS / Cloud SQL)
    DB_USER = os.environ.get("REDPULSE_DB_USER", "root")
    DB_PASSWORD = os.environ.get("REDPULSE_DB_PASSWORD", "")
    DB_HOST = os.environ.get("REDPULSE_DB_HOST", "localhost")
    DB_PORT = os.environ.get("REDPULSE_DB_PORT", "3306")
    DB_NAME = os.environ.get("REDPULSE_DB_NAME", "redpulse")
    DB_SSL_CA = os.environ.get("REDPULSE_DB_SSL_CA", None)

    # Respect an explicitly supplied database URI (used by isolated tests).
    _DATABASE_URI_OVERRIDE = os.environ.get("SQLALCHEMY_DATABASE_URI")

    # Default to the configured MySQL/MariaDB database.
    SQLALCHEMY_DATABASE_URI = _DATABASE_URI_OVERRIDE or (
        f"mysql+pymysql://{DB_USER}:{quote_plus(DB_PASSWORD)}"
        f"@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )

    if DB_SSL_CA and not _DATABASE_URI_OVERRIDE:
        SQLALCHEMY_DATABASE_URI += (
            f"?ssl_ca={DB_SSL_CA}"
            "&ssl_verify_cert=true"
            "&ssl_verify_identity=true"
        )

    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # SQLite does not use the MySQL QueuePool settings.
    if SQLALCHEMY_DATABASE_URI.startswith("sqlite:"):
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_pre_ping": True
        }
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_size": 10,
            "max_overflow": 20,
            "pool_recycle": 280,
            "pool_pre_ping": True,
            "pool_timeout": 10
        }

    # Flask & JWT Security Secrets
    SECRET_KEY = (
        os.environ.get("REDPULSE_SECRET_KEY")
        or os.environ.get("SECRET_KEY")
        or "redpulse_emergency_blood_secret_key_session_2026_hmac_32bytes_min"
    )
    JWT_SECRET_KEY = (
        os.environ.get("REDPULSE_JWT_SECRET_KEY")
        or os.environ.get("JWT_SECRET_KEY")
        or "redpulse_jwt_token_signing_key_security_standard_32bytes_min_sha256"
    )

    # Require explicitly supplied secrets in production.
    if os.environ.get("REDPULSE_ENV", "").lower() == "production":
        required_secrets = (
            "REDPULSE_SECRET_KEY",
            "REDPULSE_JWT_SECRET_KEY",
        )

        for secret_name in required_secrets:
            secret_value = os.environ.get(secret_name, "")
            if len(secret_value.encode("utf-8")) < 32:
                raise RuntimeError(
                    f"{secret_name} must contain at least 32 bytes in production."
                )

    # Twilio SMS & Voice Configuration
    TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID")
    TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN")
    TWILIO_PHONE_NUMBER = os.environ.get("TWILIO_PHONE_NUMBER")
    TWILIO_PUBLIC_BASE_URL = os.environ.get("TWILIO_PUBLIC_BASE_URL")
    TWILIO_MOCK_MODE = os.environ.get("TWILIO_MOCK_MODE", "true").lower() in ("true", "1", "yes")

    # Geocoding & Mapping Configuration
    GEOCODING_PROVIDER = os.environ.get("GEOCODING_PROVIDER", "osm")  # 'osm', 'google', 'offline'
    GEOCODING_API_KEY = os.environ.get("GEOCODING_API_KEY", None)
    MAP_PROVIDER = os.environ.get("MAP_PROVIDER", "osm")  # 'osm', 'google'

    # Cloud Storage Configuration (Local vault vs S3 / GCS adapter)
    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "local")  # 'local', 's3', 'gcs'
    STORAGE_LOCAL_DIR = os.environ.get(
        "STORAGE_LOCAL_DIR",
        os.path.join(os.path.dirname(__file__), "vault", "donor_docs")
    )
    STORAGE_BUCKET_NAME = os.environ.get("STORAGE_BUCKET_NAME", None)
    STORAGE_ACCESS_KEY = os.environ.get("STORAGE_ACCESS_KEY", None)
    STORAGE_SECRET_KEY = os.environ.get("STORAGE_SECRET_KEY", None)
    STORAGE_REGION = os.environ.get("STORAGE_REGION", "ap-south-1")

    # Security & Policy Controls
    MFA_REQUIRED_FOR_ADMIN = os.environ.get("MFA_REQUIRED_FOR_ADMIN", "false").lower() in ("true", "1", "yes")
    DOCUMENT_REVIEW_AUTO_APPROVE = False  # Always require authorized medical reviewer sign-off