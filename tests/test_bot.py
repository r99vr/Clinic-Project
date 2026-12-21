from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.bot import webhook
from app.bot.rate_limit import RateLimitMiddleware


def test_rate_limit_window():
    rl = RateLimitMiddleware(max_per_hour=3)
    assert [rl.allow(1, now=t) for t in (0, 1, 2, 3)] == [True, True, True, False]
    assert rl.allow(2, now=3)  # other chats unaffected
    assert rl.allow(1, now=3601)  # window slid


def test_webhook_rejects_bad_secret(monkeypatch):
    monkeypatch.setattr(webhook.settings, "telegram_webhook_secret", "s3cret")
    monkeypatch.setattr(webhook, "_bot", object())
    monkeypatch.setattr(webhook, "_dp", object())
    app = FastAPI()
    app.include_router(webhook.router)
    client = TestClient(app)
    r = client.post(webhook.WEBHOOK_PATH, json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
    assert r.status_code == 403


def test_webhook_off_without_token(monkeypatch):
    monkeypatch.setattr(webhook, "_bot", None)
    app = FastAPI()
    app.include_router(webhook.router)
    assert TestClient(app).post(webhook.WEBHOOK_PATH, json={}).status_code == 503
