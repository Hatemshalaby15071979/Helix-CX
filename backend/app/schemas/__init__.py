"""Request/response schemas.

Every inbound model forbids unknown fields. A client that sends ``tenant_id``,
``id`` or ``embedding`` gets a 422 instead of having it written to the row,
which is what made mass assignment possible in the previous implementation.
"""

from app.schemas.approval import (
    ApprovalActionCreate,
    ApprovalCreate,
    ApprovalDecision,
    ApprovalExecutionRead,
    ApprovalRead,
)
from app.schemas.customer import CustomerCreate, CustomerRead, CustomerUpdate
from app.schemas.document import (
    CitationRead,
    DocumentCreate,
    DocumentRead,
    DocumentUpdate,
    RetrievalRequest,
    RetrievalResponse,
)

__all__ = [
    "ApprovalActionCreate",
    "ApprovalCreate",
    "ApprovalDecision",
    "ApprovalExecutionRead",
    "ApprovalRead",
    "CitationRead",
    "CustomerCreate",
    "CustomerRead",
    "CustomerUpdate",
    "DocumentCreate",
    "DocumentRead",
    "DocumentUpdate",
    "RetrievalRequest",
    "RetrievalResponse",
]
