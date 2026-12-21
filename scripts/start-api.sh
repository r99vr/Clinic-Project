#!/bin/sh
# Apply migrations, then start the API (bot webhook + workers run inside it).
set -e
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers
