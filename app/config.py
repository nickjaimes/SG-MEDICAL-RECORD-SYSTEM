from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SG_", env_file=".env", extra="ignore")

    db_url: str = "sqlite:///./sg_medical.db"
    jwt_secret: str = "dev-only-change-me"
    jwt_alg: str = "HS256"
    token_ttl_min: int = 60
    clock_skew_s: int = 300

    alert_cooldown_s: int = 300          # per (patient, rule) suppression
    escalation_after_s: int = 600        # warning → escalated if unacked
    critical_rebroadcast_s: int = 900    # re-broadcast unacked criticals

    news_medium: int = 5
    news_high: int = 7

    demo_mode: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
