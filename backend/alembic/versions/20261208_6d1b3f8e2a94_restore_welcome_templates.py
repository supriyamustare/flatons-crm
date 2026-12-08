"""Put the welcome and CRM introduction email drafts back under Communications if neither a draft nor a version
in use exists (e.g. they were retired). The wording is the company's format, as in services/comms.py.

Revision ID: 6d1b3f8e2a94
Revises: 2f7a9c1e4b60
Create Date: 2026-12-08 13:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "6d1b3f8e2a94"
down_revision: str | Sequence[str] | None = "2f7a9c1e4b60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from app.services.comms import EVENTS

    bind = op.get_bind()
    for event in ("booking_welcome", "crm_introduction"):
        live = bind.execute(
            sa.text(
                "SELECT count(*) FROM comm_templates WHERE event = :e AND channel = 'email' "
                "AND project_id IS NULL AND status IN ('draft', 'approved')"
            ),
            {"e": event},
        ).scalar()
        if live:
            continue
        version = bind.execute(
            sa.text(
                "SELECT coalesce(max(version), 0) + 1 FROM comm_templates "
                "WHERE event = :e AND channel = 'email' AND project_id IS NULL"
            ),
            {"e": event},
        ).scalar()
        bind.execute(
            sa.text(
                "INSERT INTO comm_templates (event, channel, version, language, subject, body, mandatory, "
                "delay_minutes, status) VALUES (:e, 'email', :v, 'English', :s, :b, false, 0, 'draft')"
            ),
            {"e": event, "v": version, "s": EVENTS[event]["subject"], "b": EVENTS[event]["email"]},
        )


def downgrade() -> None:
    pass  # drafts are kept: they may have been edited or approved since
