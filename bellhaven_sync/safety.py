"""Stop CRM writes unless a person has approved that specific change."""


class WriteNotApproved(RuntimeError):
    """Raised when code tries to create or edit a CRM record without approval."""


def assert_write_allowed(allow_writes: bool, approved: bool, action: str) -> None:
    """Allow a write only when both locks are open.

    ``allow_writes`` comes from the local environment and defaults to off.
    ``approved`` must be passed as True by the person reviewing that change.
    Either lock being closed refuses the action. Nothing in this function
    sends a request.
    """
    if allow_writes is True and approved is True:
        return
    raise WriteNotApproved(
        f"Refusing to {action}. CRM records stay unchanged until a person "
        "explicitly approves that change."
    )
