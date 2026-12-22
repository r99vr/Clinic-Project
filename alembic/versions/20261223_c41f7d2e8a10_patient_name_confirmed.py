"""patients.name_confirmed: the bot asks for the name instead of using the Telegram one

Revision ID: c41f7d2e8a10
Revises: b93273a9c7e9
Create Date: 2026-12-23 02:20:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c41f7d2e8a10'
down_revision: Union[str, None] = 'b93273a9c7e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'patients',
        sa.Column('name_confirmed', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    )
    # Patients who joined through the bot were saved under their Telegram profile
    # name, so the bot asks them once on their next message.
    op.execute("UPDATE patients SET name_confirmed = false WHERE telegram_chat_id IS NOT NULL")


def downgrade() -> None:
    op.drop_column('patients', 'name_confirmed')
