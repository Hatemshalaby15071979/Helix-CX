"""p3 ingestion state versioning tenant chunks

Revision ID: bd9d409a79f2
Revises: 801251257afd
Create Date: 2026-11-27 14:21:14.502626

Adds the ingestion state machine, document version chain and the denormalised
tenant/version/normalised-text columns on chunks. ``document_chunks.tenant_id``
is added nullable, backfilled from the owning document, then made NOT NULL, so
the migration is safe on a populated database.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bd9d409a79f2"
down_revision: str | None = "801251257afd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- document_chunks -------------------------------------------------
    dialect_name = op.get_bind().dialect.name

    # Backfill tenant from the owning document before enforcing NOT NULL.
    # PostgreSQL syntax: UPDATE ... FROM
    # SQLite syntax: UPDATE ... JOIN
    if dialect_name == "postgresql":
        op.add_column("document_chunks", sa.Column("tenant_id", sa.UUID(), nullable=True))
    elif dialect_name == "sqlite":
        # SQLite needs batch mode for adding nullable column
        with op.batch_alter_table("document_chunks") as batch_op:
            batch_op.add_column(sa.Column("tenant_id", sa.UUID(), nullable=True))

    op.add_column(
        "document_chunks",
        sa.Column("document_version", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column("document_chunks", sa.Column("normalized_text", sa.Text(), nullable=True))
    op.add_column(
        "document_chunks", sa.Column("similarity_key", sa.String(length=64), nullable=True)
    )
    op.add_column("document_chunks", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.add_column(
        "document_chunks", sa.Column("source_location", sa.String(length=255), nullable=True)
    )
    op.add_column("document_chunks", sa.Column("embedding_dimensions", sa.Integer(), nullable=True))

    # Backfill tenant from the owning document
    if dialect_name == "postgresql":
        op.execute(
            """
            UPDATE document_chunks AS c
            SET tenant_id = d.tenant_id
            FROM documents AS d
            WHERE c.document_id = d.id
            """
        )
    elif dialect_name == "sqlite":
        op.execute(
            """
            UPDATE document_chunks
            SET tenant_id = (SELECT tenant_id FROM documents WHERE documents.id = document_chunks.document_id)
            """
        )
    else:
        op.execute(
            """
            UPDATE document_chunks
            SET tenant_id = (SELECT tenant_id FROM documents WHERE id = document_chunks.document_id)
            """
        )

    # Make tenant_id NOT NULL (PostgreSQL only - SQLite doesn't support altering column nullability)
    if dialect_name == "postgresql":
        op.alter_column("document_chunks", "tenant_id", nullable=False)

    # Create indexes and constraints - use batch mode for SQLite
    if dialect_name == "sqlite":
        with op.batch_alter_table("document_chunks") as batch_op:
            batch_op.create_index("ix_document_chunks_tenant", ["tenant_id"])
            batch_op.create_index(
                "ix_document_chunks_tenant_document",
                ["tenant_id", "document_id"],
            )
            batch_op.create_unique_constraint(
                "uq_document_chunks_document_index",
                ["document_id", "chunk_index"],
            )
            batch_op.create_foreign_key(
                "fk_document_chunks_tenant_id_tenants",
                "tenants",
                ["tenant_id"],
                ["id"],
            )
    else:
        op.create_index("ix_document_chunks_tenant", "document_chunks", ["tenant_id"], unique=False)
        op.create_index(
            "ix_document_chunks_tenant_document",
            "document_chunks",
            ["tenant_id", "document_id"],
            unique=False,
        )
        op.create_unique_constraint(
            "uq_document_chunks_document_index",
            "document_chunks",
            ["document_id", "chunk_index"],
        )
        op.create_foreign_key(
            "fk_document_chunks_tenant_id_tenants",
            "document_chunks",
            "tenants",
            ["tenant_id"],
            ["id"],
        )

    # --- documents -------------------------------------------------------
    op.add_column(
        "documents",
        sa.Column(
            "ingestion_status",
            sa.String(length=20),
            server_default="received",
            nullable=False,
        ),
    )
    op.add_column("documents", sa.Column("storage_key", sa.String(length=255), nullable=True))
    op.add_column("documents", sa.Column("mime_type", sa.String(length=100), nullable=True))
    op.add_column("documents", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.add_column("documents", sa.Column("failure_stage", sa.String(length=20), nullable=True))
    op.add_column("documents", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("page_count", sa.Integer(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("chunk_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("documents", sa.Column("previous_version_id", sa.UUID(), nullable=True))

    # Create indexes and constraints for documents - use batch mode for SQLite
    if dialect_name == "sqlite":
        with op.batch_alter_table("documents") as batch_op:
            batch_op.create_index(
                "ix_documents_tenant_content_hash",
                ["tenant_id", "content_hash"],
            )
            batch_op.create_index(
                "ix_documents_tenant_ingestion",
                ["tenant_id", "ingestion_status"],
            )
            batch_op.create_unique_constraint(
                "uq_documents_tenant_storage_key",
                ["tenant_id", "storage_key"],
            )
            batch_op.create_foreign_key(
                "fk_documents_previous_version_id_documents",
                "documents",
                ["previous_version_id"],
                ["id"],
            )
    else:
        op.create_index(
            "ix_documents_tenant_content_hash",
            "documents",
            ["tenant_id", "content_hash"],
            unique=False,
        )
        op.create_index(
            "ix_documents_tenant_ingestion",
            "documents",
            ["tenant_id", "ingestion_status"],
            unique=False,
        )
        op.create_unique_constraint(
            "uq_documents_tenant_storage_key",
            "documents",
            ["tenant_id", "storage_key"],
        )
        op.create_foreign_key(
            "fk_documents_previous_version_id_documents",
            "documents",
            "documents",
            ["previous_version_id"],
            ["id"],
        )


def downgrade() -> None:
    dialect_name = op.get_bind().dialect.name

    if dialect_name == "sqlite":
        with op.batch_alter_table("documents") as batch_op:
            batch_op.drop_index("ix_documents_tenant_ingestion")
            batch_op.drop_index("ix_documents_tenant_content_hash")
            batch_op.drop_constraint("uq_documents_tenant_storage_key", type_="unique")
            batch_op.drop_constraint("fk_documents_previous_version_id_documents", type_="foreignkey")
            batch_op.drop_column("previous_version_id")
            batch_op.drop_column("chunk_count")
            batch_op.drop_column("page_count")
            batch_op.drop_column("indexed_at")
            batch_op.drop_column("extracted_at")
            batch_op.drop_column("error_message")
            batch_op.drop_column("failure_stage")
            batch_op.drop_column("content_hash")
            batch_op.drop_column("mime_type")
            batch_op.drop_column("storage_key")
            batch_op.drop_column("ingestion_status")

        with op.batch_alter_table("document_chunks") as batch_op:
            batch_op.drop_index("ix_document_chunks_tenant_document")
            batch_op.drop_index("ix_document_chunks_tenant")
            batch_op.drop_constraint("uq_document_chunks_document_index", type_="unique")
            batch_op.drop_constraint("fk_document_chunks_tenant_id_tenants", type_="foreignkey")
            batch_op.drop_column("tenant_id")
            batch_op.drop_column("document_version")
            batch_op.drop_column("normalized_text")
            batch_op.drop_column("similarity_key")
            batch_op.drop_column("content_hash")
            batch_op.drop_column("source_location")
            batch_op.drop_column("embedding_dimensions")
    else:
        op.drop_constraint(
            "fk_documents_previous_version_id_documents", "documents", type_="foreignkey"
        )
        op.drop_constraint("uq_documents_tenant_storage_key", "documents", type_="unique")
        op.drop_index("ix_documents_tenant_ingestion", table_name="documents")
        op.drop_index("ix_documents_tenant_content_hash", table_name="documents")
        op.drop_column("documents", "previous_version_id")
        op.drop_column("documents", "chunk_count")
        op.drop_column("documents", "page_count")
        op.drop_column("documents", "indexed_at")
        op.drop_column("documents", "extracted_at")
        op.drop_column("documents", "error_message")
        op.drop_column("documents", "failure_stage")
        op.drop_column("documents", "content_hash")
        op.drop_column("documents", "mime_type")
        op.drop_column("documents", "storage_key")
        op.drop_column("documents", "ingestion_status")

        op.drop_constraint(
            "fk_document_chunks_tenant_id_tenants", "document_chunks", type_="foreignkey"
        )
        op.drop_constraint("uq_document_chunks_document_index", "document_chunks", type_="unique")
        op.drop_index("ix_document_chunks_tenant_document", table_name="document_chunks")
        op.drop_index("ix_document_chunks_tenant", table_name="document_chunks")
        op.drop_column("document_chunks", "embedding_dimensions")
        op.drop_column("document_chunks", "source_location")
        op.drop_column("document_chunks", "content_hash")
        op.drop_column("document_chunks", "similarity_key")
        op.drop_column("document_chunks", "normalized_text")
        op.drop_column("document_chunks", "document_version")
        op.drop_column("document_chunks", "tenant_id")
