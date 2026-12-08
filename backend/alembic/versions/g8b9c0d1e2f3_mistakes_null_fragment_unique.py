"""partial unique indexes for mistakes with nullable correction_id

Revision ID: g8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "g8b9c0d1e2f3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("uq_mistakes_kp_correction_fragment", table_name="mistakes")

    # 清理可能已存在的 NULL 重复行，否则无法建部分唯一索引
    op.execute(
        """
        DELETE FROM mistakes a
        USING mistakes b
        WHERE a.correction_id IS NULL
          AND b.correction_id IS NULL
          AND a.knowledge_point_id = b.knowledge_point_id
          AND a.fragment = b.fragment
          AND a.ctid > b.ctid
        """
    )

    op.create_index(
        "uq_mistakes_kp_correction_fragment",
        "mistakes",
        ["knowledge_point_id", "correction_id", "fragment"],
        unique=True,
        postgresql_where=sa.text("correction_id IS NOT NULL"),
    )
    op.create_index(
        "uq_mistakes_kp_null_fragment",
        "mistakes",
        ["knowledge_point_id", "fragment"],
        unique=True,
        postgresql_where=sa.text("correction_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_mistakes_kp_null_fragment", table_name="mistakes")
    op.drop_index("uq_mistakes_kp_correction_fragment", table_name="mistakes")
    op.create_index(
        "uq_mistakes_kp_correction_fragment",
        "mistakes",
        ["knowledge_point_id", "correction_id", "fragment"],
        unique=True,
    )
