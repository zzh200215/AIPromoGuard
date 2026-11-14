"""add citation_level to review_results

Revision ID: d8a5390447e6
Revises: a7c4f1e9b3d2
Create Date: 2026-11-14 18:44:43.145899

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd8a5390447e6'
down_revision: str | None = 'a7c4f1e9b3d2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """结论的依据强度：direct（条款原文直接禁止）/ indirect（兜底条款）。

    存量行为 NULL（2026-11-14 前规则侧只有法规名、未区分两级），报告与 API 把 NULL
    视为"未标注"而不是"直接"，避免历史结论被默认升级成强依据。
    """
    op.add_column(
        "review_results",
        sa.Column("citation_level", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("review_results", "citation_level")
