"""add detector to review_results

Revision ID: 1addf3ea189a
Revises: d8a5390447e6
Create Date: 2026-11-16 16:52:56.683732

为什么是手写而不是 `--autogenerate` 的原样产物
----------------------------------------------
autogenerate 生成了 900 行、几百个 `op.alter_column(..., comment=...)`，
那是**注释编码伪差异**：库里存的是 utf8mb4，SQLAlchemy 读出来的中文注释在某些连接参数下
变成乱码，比对时就被判成"注释变了"。逐条执行只会把正确注释改成乱码，是净损失。

本次真实变更只有一列：

    review_results.detector  VARCHAR(16) NULL

记录"这条结论是用什么方式检出的"（regex/keyword/absence/semantic/composite；
LLM/VLM 路为 NULL）。不给默认值：存量行保持 NULL，表示"当时未记录"，而不是假装是 regex。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1addf3ea189a"
down_revision: str | None = "d8a5390447e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "review_results",
        sa.Column("detector", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("review_results", "detector")
