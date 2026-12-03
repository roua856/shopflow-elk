"""Configuration: every setting comes from environment variables (see .env.example)."""
import os


def load_config():
    env = os.getenv
    return {
        "ES_HOST": env("ES_HOST", "http://elasticsearch:9200"),
        "MONGO_URI": env("MONGO_URI", "mongodb://mongodb:27017"),
        "MONGO_DB": env("MONGO_DB", "shopflow"),
        "REDIS_URL": env("REDIS_URL", "redis://redis:6379/0"),
        "LOGSTASH_URL": env("LOGSTASH_URL", "http://logstash:9600"),
        "SECRET_KEY": env("FLASK_SECRET_KEY", "change-me"),
        "SESSION_TTL": int(env("SESSION_TTL_SECONDS", "28800")),   # 8 h, as designed
        "COOKIE_SECURE": env("COOKIE_SECURE", "false").lower() == "true",
        "UPLOAD_DIR": env("UPLOAD_DIR", "/data/uploads"),
        "MAX_CONTENT_LENGTH": int(env("MAX_UPLOAD_MB", "100")) * 1024 * 1024,
        "RATE_LIMIT_PER_MIN": int(env("RATE_LIMIT_PER_MIN", "100")),
        "LOGIN_LIMIT_PER_MIN": int(env("LOGIN_LIMIT_PER_MIN", "10")),
        "INGEST_TIMEOUT_SECONDS": int(env("INGEST_TIMEOUT_SECONDS", "180")),
        "SEARCH_CACHE_TTL": int(env("SEARCH_CACHE_TTL", "60")),
        "SEED_PASSWORD": env("SEED_PASSWORD", "ChangeMe-2026"),
    }
