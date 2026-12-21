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
    # Reminder agent (24h and 2h before each appointment).
    reminders_enabled: bool = True
    reminder_interval_seconds: int = 60
    reminder_use_llm: bool = True
    # Recall and treatment-plan follow-up agents: once a day at this clinic-local hour.
    recall_enabled: bool = True
    recall_hour: int = 9
    plan_followup_enabled: bool = True
    plan_followup_hour: int = 10
    moyasar_secret_key: str = ""
    moyasar_publishable_key: str = ""
    google_review_url: str = ""
    # Telegram chat id that receives low ratings privately (the clinic manager). Empty = dashboard only.
    manager_telegram_chat_id: int | None = None
    # Run the background workers (waitlist, reviews) inside the api process.
    workers_enabled: bool = True
    # Staff dashboard: if set, the dashboard asks for this token once. Empty = open (local dev).
    dashboard_token: str = ""


settings = Settings()
