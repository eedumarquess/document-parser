"""Who can do what. Roles come from the x-role header, already validated."""

from ..kernel.constants import Role
from ..kernel.errors import AuthorizationError
from ..kernel.records import AuditActor


def ensure_can_submit(actor: AuditActor) -> None:
    if actor.role != Role.OWNER:
        raise AuthorizationError("Only OWNER can submit new documents")


def ensure_can_read(actor: AuditActor) -> None:
    if actor.role not in (Role.OWNER, Role.OPERATOR):
        raise AuthorizationError("Only OWNER or OPERATOR can read jobs and results")


def ensure_can_reprocess(actor: AuditActor) -> None:
    if actor.role != Role.OWNER:
        raise AuthorizationError("Only OWNER can request reprocessing")
