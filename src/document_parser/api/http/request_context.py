"""Caller identity and trace id, read from the optional headers."""

from typing import Annotated

from fastapi import Depends, Header, Request

from ...kernel.constants import Role
from ...kernel.errors import ValidationError
from ...kernel.records import AuditActor
from ..operations import RequestContext

TRACE_ID_HEADER = "x-trace-id"
DEFAULT_ACTOR_ID = "local-owner"

_ACCEPTED_ROLES = [role.value for role in Role]


def resolve_request_context(
    request: Request,
    x_role: Annotated[
        str | None, Header(description="Defaults to OWNER. Accepted values: OWNER, OPERATOR.")
    ] = None,
    x_trace_id: Annotated[
        str | None, Header(description="Request correlation. Generated automatically when omitted.")
    ] = None,
    x_actor_id: Annotated[
        str | None, Header(description=f"Identifies the caller. Defaults to {DEFAULT_ACTOR_ID}.")
    ] = None,
) -> RequestContext:
    role = Role.OWNER if x_role is None else x_role
    if role not in _ACCEPTED_ROLES:
        raise ValidationError(
            "Invalid x-role header",
            {"header": "x-role", "acceptedValues": _ACCEPTED_ROLES, "receivedValue": x_role},
        )
    actor = AuditActor(actor_id=x_actor_id or DEFAULT_ACTOR_ID, role=Role(role))
    # The middleware has already generated the id when the header is missing.
    return RequestContext(actor, x_trace_id or request.state.trace_id)


Context = Annotated[RequestContext, Depends(resolve_request_context)]
