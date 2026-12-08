"""knowledge cards master-detail structure

Revision ID: f7a8b9c0d1e2
Revises: e5f6a7b8c9d0
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_points",
        sa.Column("instance_count", sa.Integer(), nullable=False, server_default="0"),
    )

    # 旧「加入错题集」允许重复点击，先按 (知识点, 纠错记录, 片段) 去重
    op.execute(
        """
        DELETE FROM mistakes a
        USING mistakes b
        WHERE a.knowledge_point_id IS NOT NULL
          AND a.knowledge_point_id = b.knowledge_point_id
          AND a.correction_id IS NOT DISTINCT FROM b.correction_id
          AND a.fragment = b.fragment
          AND a.ctid > b.ctid
        """
    )

    # 先建唯一索引，回填时才能 ON CONFLICT DO NOTHING
    op.create_index(
        "uq_mistakes_kp_correction_fragment",
        "mistakes",
        ["knowledge_point_id", "correction_id", "fragment"],
        unique=True,
    )

    # 从 examples JSONB 回填实例；reason 反查原始纠错报告
    op.execute(
        """
        INSERT INTO mistakes (
            id, user_id, correction_id, knowledge_point_id, error_type,
            source_text, fragment, fix, reason, created_at
        )
        SELECT
            gen_random_uuid(),
            kp.user_id,
            NULLIF(e->>'correction_id', '')::uuid,
            kp.id,
            kp.error_type,
            COALESCE(e->>'source', ''),
            COALESCE(e->>'fragment', ''),
            COALESCE(e->>'fix', ''),
            COALESCE((
                SELECT err->>'reason'
                FROM corrections c, jsonb_array_elements(c.report->'errors') err
                WHERE c.id = NULLIF(e->>'correction_id', '')::uuid
                  AND err->>'fragment' = COALESCE(e->>'fragment', '')
                LIMIT 1
            ), ''),
            now()
        FROM knowledge_points kp, jsonb_array_elements(kp.examples) e
        ON CONFLICT DO NOTHING
        """
    )

    # 旧「加入错题集」产生的无归属行无法挂到规则上
    op.execute("DELETE FROM mistakes WHERE knowledge_point_id IS NULL")
    op.alter_column("mistakes", "knowledge_point_id", nullable=False)
    op.drop_constraint(
        "mistakes_knowledge_point_id_fkey", "mistakes", type_="foreignkey"
    )
    op.create_foreign_key(
        "mistakes_knowledge_point_id_fkey",
        "mistakes",
        "knowledge_points",
        ["knowledge_point_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # 按实例重算计数与首末时间
    op.execute(
        """
        UPDATE knowledge_points kp
        SET occurrence_count = s.occ,
            instance_count = s.inst,
            first_seen_at = s.first_at,
            last_seen_at = s.last_at
        FROM (
            SELECT knowledge_point_id,
                   COUNT(DISTINCT correction_id) AS occ,
                   COUNT(*) AS inst,
                   MIN(created_at) AS first_at,
                   MAX(created_at) AS last_at
            FROM mistakes
            GROUP BY knowledge_point_id
        ) s
        WHERE kp.id = s.knowledge_point_id
        """
    )
    # 没有任何实例的旧卡片（曾记录但例句全部匹配失败）计数归零
    op.execute(
        """
        UPDATE knowledge_points
        SET occurrence_count = 0, instance_count = 0
        WHERE id NOT IN (SELECT DISTINCT knowledge_point_id FROM mistakes)
        """
    )

    op.drop_column("knowledge_points", "examples")

    op.create_index(
        "ix_knowledge_points_user_last_seen",
        "knowledge_points",
        [sa.text("user_id"), sa.text("last_seen_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_points_user_last_seen", table_name="knowledge_points")
    op.add_column(
        "knowledge_points",
        sa.Column(
            "examples",
            sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.alter_column("mistakes", "knowledge_point_id", nullable=True)
    op.drop_index("uq_mistakes_kp_correction_fragment", table_name="mistakes")
    op.drop_column("knowledge_points", "instance_count")
