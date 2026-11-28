"""Persist Growth Challenge scheduler state and challenge signatures.

Revision ID: 7a1c9e2d4f60
Revises: cc8f2a91d7e6, d1e2f3a4b5c6
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7a1c9e2d4f60"
down_revision: Union[str, Sequence[str], None] = (
    "cc8f2a91d7e6",
    "d1e2f3a4b5c6",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    return table_name in sa.inspect(op.get_bind()).get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return table_name in inspector.get_table_names() and column_name in {
        column["name"] for column in inspector.get_columns(table_name)
    }


def _has_columns(table_name: str, *column_names: str) -> bool:
    return all(_column_exists(table_name, column_name) for column_name in column_names)


def upgrade() -> None:
    # Older releases reset the clock to nine hours after finalization. The
    # canonical due time is nine hours after round start, regardless of downtime.
    if _has_columns("growth_rounds", "started_at", "next_round_at"):
        op.execute(
            "UPDATE growth_rounds "
            "SET next_round_at = started_at + INTERVAL '9 hours'"
        )

    if _table_exists("growth_rounds") and not _column_exists(
        "growth_rounds", "challenge_signature"
    ):
        op.add_column(
            "growth_rounds",
            sa.Column("challenge_signature", sa.String(length=240), nullable=True),
        )

    if _has_columns(
        "growth_rounds", "challenge_signature", "challenge_type", "challenge_angle"
    ):
        op.execute(
            "UPDATE growth_rounds "
            "SET challenge_signature = left("
            "  challenge_type || '|' || "
            "  COALESCE(NULLIF(challenge_angle, ''), 'legacy challenge'), "
            "  240"
            ") "
            "WHERE challenge_signature IS NULL"
        )

    if not _table_exists("growth_scheduler_state"):
        op.create_table(
            "growth_scheduler_state",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("last_round_started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "current_phase",
                sa.String(length=24),
                nullable=False,
                server_default="idle",
            ),
            sa.Column("next_round_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.PrimaryKeyConstraint("id"),
        )

    if _has_columns("growth_scheduler_state", "id", "current_phase"):
        if _has_columns("growth_rounds", "started_at", "status"):
            op.execute(
                "INSERT INTO growth_scheduler_state "
                "(id, last_round_started_at, current_phase, next_round_at) "
                "SELECT 1, started_at, status, "
                "started_at + INTERVAL '9 hours' "
                "FROM growth_rounds ORDER BY started_at DESC LIMIT 1 "
                "ON CONFLICT (id) DO NOTHING"
            )
        op.execute(
            "INSERT INTO growth_scheduler_state (id, current_phase) "
            "SELECT 1, 'idle' "
            "WHERE NOT EXISTS (SELECT 1 FROM growth_scheduler_state WHERE id = 1) "
            "ON CONFLICT (id) DO NOTHING"
        )


def downgrade() -> None:
    if _table_exists("growth_scheduler_state"):
        op.drop_table("growth_scheduler_state")
    if _column_exists("growth_rounds", "challenge_signature"):
        op.drop_column("growth_rounds", "challenge_signature")
