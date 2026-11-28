"""p4 temporal validity and supersession

Adds the temporal columns retrieval filters on:

* ``effective_from`` / ``effective_to`` — the interval in which a document is
  the current version of its policy;
* ``superseded_by_id`` — the forward link of the version chain, which
  ``previous_version_id`` only records backwards.

Existing published documents are backfilled with ``effective_from =
COALESCE(published_at, created_at)``. Without the backfill, every document
already in the database would have an unknown validity and current-policy
questions would start refusing after the upgrade.

Revision ID: dbc187cb14cf
Revises: 4a149c34597c
Create Date: 2026-11-27 16:08:18.306451

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "dbc187cb14cf"
down_revision: str | None = "4a149c34597c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect_name = op.get_bind().dialect.name

    op.add_column(
        "documents", sa.Column("effective_from", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("documents", sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("superseded_by_id", sa.UUID(), nullable=True))

    # Create foreign key and index using batch mode for SQLite
    if dialect_name == "sqlite":
        with op.batch_alter_table("documents") as batch_op:
            batch_op.create_foreign_key(
                "fk_documents_superseded_by_id_documents",
                "documents",
                ["superseded_by_id"],
                ["id"],
            )
            batch_op.create_index(
                "ix_documents_tenant_effective",
                ["tenant_id", "effective_from", "effective_to"],
            )
    else:
        op.create_foreign_key(
            "fk_documents_superseded_by_id_documents",
            "documents",
            "documents",
            ["superseded_by_id"],
            ["id"],
        )
        op.create_index(
            "ix_documents_tenant_effective",
            "documents",
            ["tenant_id", "effective_from", "effective_to"],
            unique=False,
        )

    # Backfill so already-published documents keep a known validity interval.
    op.execute(
        """
        UPDATE documents
           SET effective_from = COALESCE(published_at, created_at)
         WHERE status = 'published'
           AND effective_from IS NULL
        """
    )


def downgrade() -> None:
    dialect_name = op.get_bind().dialect.name

    if dialect_name == "sqlite":
        with op.batch_alter_table("documents") as batch_op:
            batch_op.drop_index("ix_documents_tenant_effective")
            batch_op.drop_constraint("fk_documents_superseded_by_id_documents", type_="foreignkey")
            batch_op.drop_column("superseded_by_id")
            batch_op.drop_column("effective_to")
            batch_op.drop_column("effective_from")
    else:
        op.drop_index("ix_documents_tenant_effective", table_name="documents")
        op.drop_constraint("fk_documents_superseded_by_id_documents", "documents", type_="foreignkey")
        op.drop_column("documents", "superseded_by_id")
        op.drop_column("documents", "effective_to")
        op.drop_column("documents", "effective_from")
