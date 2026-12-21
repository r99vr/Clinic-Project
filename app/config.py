from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://clinic:clinic@localhost:5432/clinic"
    clinic_timezone: str = "Asia/Riyadh"

    # The model can be swapped from .env without touching the code.
    llm_model: str = "deepseek:deepseek-flash"
    deepseek_api_key: str = ""

    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    public_base_url: str = "http://localhost"
    reception_max_messages_per_hour: int = 30
    moyasar_secret_key: str = ""
    moyasar_publishable_key: str = ""
    google_review_url: str = ""


settings = Settings()
