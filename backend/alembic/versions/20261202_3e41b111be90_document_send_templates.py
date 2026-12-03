"""document send templates

Revision ID: 3e41b111be90
Revises: 303b509ae232
Create Date: 2026-12-02 16:39:29.130006

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3e41b111be90"
down_revision: str | Sequence[str] | None = "303b509ae232"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Starting drafts (approved under Communications before use)
    t = sa.table(
        "comm_templates",
        sa.column("event"),
        sa.column("channel"),
        sa.column("version"),
        sa.column("language"),
        sa.column("subject"),
        sa.column("body"),
        sa.column("mandatory"),
        sa.column("delay_minutes"),
        sa.column("status"),
    )
    op.bulk_insert(
        t,
        [
            {**r, "version": 1, "language": "English", "delay_minutes": 0, "status": "draft"}
            for r in [
                {
                    "event": "document_shared",
                    "channel": "email",
                    "subject": "{project} unit {unit}: {document}",
                    "body": "Dear {customer},\n\nPlease find attached {document} for unit {unit} at {project}. Please contact your relationship executive if you have any questions.\n\nRef {case_code}.\n{company}",
                    "mandatory": False,
                },
                {
                    "event": "document_to_bank",
                    "channel": "email",
                    "subject": "{customer}, unit {unit} at {project}: {document}",
                    "body": "Dear {rm_name},\n\nPlease find attached {document} for our customer {customer}, unit {unit} at {project}, for the home loan with {lender}.\n\nRef {case_code}.\n{company}",
                    "mandatory": False,
                },
            ]
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM comm_templates WHERE event IN ('document_shared', 'document_to_bank')")
