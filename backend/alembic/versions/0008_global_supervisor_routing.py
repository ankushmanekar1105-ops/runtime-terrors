"""Global Supervisor single-active index, assignment history, and intelligent routing columns.

Revision ID: 0008_global_supervisor_routing
Revises: 0007_complaint_translation
Create Date: 2026-12-31
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_global_supervisor_routing"
down_revision: Union[str, Sequence[str], None] = "0007_complaint_translation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    # 1. grievances intelligent routing columns
    g_cols = {c["name"] for c in insp.get_columns("grievances")}
    with op.batch_alter_table("grievances") as batch:
        if "ai_suggested_department" not in g_cols:
            batch.add_column(sa.Column("ai_suggested_department", sa.String(length=255), nullable=True))
        if "ai_suggested_department_id" not in g_cols:
            batch.add_column(sa.Column("ai_suggested_department_id", sa.String(length=32), nullable=True))
        if "ai_confidence" not in g_cols:
            batch.add_column(sa.Column("ai_confidence", sa.Float(), nullable=True))
        if "supervisor_queue_category" not in g_cols:
            batch.add_column(sa.Column("supervisor_queue_category", sa.String(length=48), nullable=True))
        if "routing_source" not in g_cols:
            batch.add_column(sa.Column("routing_source", sa.String(length=48), nullable=True))
        if "pending_assignment" not in g_cols:
            batch.add_column(sa.Column("pending_assignment", sa.Boolean(), nullable=False, server_default=sa.false()))

    # 2. department_directory.is_active
    d_cols = {c["name"] for c in insp.get_columns("department_directory")}
    if "is_active" not in d_cols:
        with op.batch_alter_table("department_directory") as batch:
            batch.add_column(sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))

    # 3. assignment_history table
    if not insp.has_table("assignment_history"):
        op.create_table(
            "assignment_history",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("grievance_id", sa.String(length=64), nullable=False, index=True),
            sa.Column("task_id", sa.String(length=64), nullable=True, index=True),
            sa.Column("event_type", sa.String(length=48), nullable=False, index=True),
            sa.Column("from_department_id", sa.String(length=32), nullable=True),
            sa.Column("to_department_id", sa.String(length=32), nullable=True),
            sa.Column("from_user_id", sa.Integer(), nullable=True),
            sa.Column("to_user_id", sa.Integer(), nullable=True),
            sa.Column("from_label", sa.String(length=255), nullable=True),
            sa.Column("to_label", sa.String(length=255), nullable=True),
            sa.Column("actor_user_id", sa.Integer(), nullable=True),
            sa.Column("actor_role", sa.String(length=32), nullable=True),
            sa.Column("actor_label", sa.String(length=255), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("ai_suggested_department_id", sa.String(length=32), nullable=True),
            sa.Column("ai_confidence", sa.Float(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    # 4. Partial unique index for single active global SUPERVISOR (only if <= 1 active exists)
    active_cond = "role = 'SUPERVISOR' AND is_active = 1" if dialect == "sqlite" else "role = 'SUPERVISOR' AND is_active = TRUE"
    cnt = bind.execute(sa.text(f"SELECT COUNT(*) FROM users WHERE {active_cond}")).scalar() or 0
    if cnt <= 1:
        bind.execute(
            sa.text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_single_active_global_supervisor "
                f"ON users (role) WHERE {active_cond}"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DROP INDEX IF EXISTS uq_single_active_global_supervisor"))
    if sa.inspect(bind).has_table("assignment_history"):
        op.drop_table("assignment_history")
    with op.batch_alter_table("department_directory") as batch:
        batch.drop_column("is_active")
    with op.batch_alter_table("grievances") as batch:
        batch.drop_column("pending_assignment")
        batch.drop_column("routing_source")
        batch.drop_column("supervisor_queue_category")
        batch.drop_column("ai_confidence")
        batch.drop_column("ai_suggested_department_id")
        batch.drop_column("ai_suggested_department")
