"""Application workflow: the allowed job states and the rules every state change must pass.
Enforced in db.set_status, the only place a job's status is written."""

PIPELINE = ["Discovered", "Shortlisted", "Saved", "Pending Approval", "Approved", "Submitting", "Applied",
            "Interview", "Offer", "Closed"]
SIDE = ["Failed", "Rejected", "Expired", "Duplicate Skipped"]
STATES = PIPELINE + SIDE

APPLIED_LIKE = ("Applied", "Interview", "Offer")
# Once a job is applied to, it can only move forward or be closed: it never returns to a queue,
# so it can never be applied to twice.
AFTER_APPLIED = ("Applied", "Interview", "Offer", "Closed", "Rejected")

LABELS = {
    "Discovered": "Found, not yet checked",
    "Shortlisted": "Naukri ✓✓, eligible",
    "Pending Approval": "Resume and answers ready, waiting for you",
    "Approved": "You approved it, not yet submitted",
    "Submitting": "You opened the apply page",
    "Applied": "Applied (confirmation seen)",
    "Interview": "Interview invite received",
    "Offer": "Offer received",
    "Closed": "Closed",
}


def check(old, new, detail=None):
    """Returns None when the change is allowed, else a reason string."""
    if new not in STATES:
        return f"Unknown state: {new}"
    if old == new:
        return None
    if new == "Applied" and not (detail and str(detail).strip()):
        return "A job can be marked Applied only with the confirmation that was seen."
    if new == "Submitting" and old not in ("Approved", "Failed"):
        return "Approve the application before opening the apply page."
    if new in ("Interview", "Offer") and old not in APPLIED_LIKE:
        return f"{new} is only possible after the job was applied to."
    if old in APPLIED_LIKE and new not in AFTER_APPLIED:
        return f"This job is already {old}; it cannot go back to {new}."
    return None


def next_states(old):
    return [s for s in STATES if s != old and check(old, s, "x") is None]
