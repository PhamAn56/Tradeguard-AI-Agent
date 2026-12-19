"""The seven ways an Agent run can end (BRD v1.3, masterplan K04)."""

from enum import Enum


class StopReason(str, Enum):
    COMPLETED = "COMPLETED"                # the agent called finish()
    WAITING_HUMAN = "WAITING_HUMAN"        # finished, a person must act (callback, confirm a fact)
    WAITING_EXTERNAL = "WAITING_EXTERNAL"  # finished, waiting for a supplier/forwarder document
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"  # steps, tokens or time ran out
    NO_PROGRESS = "NO_PROGRESS"            # repeated calls that bring no new information
    POLICY_DENIED = "POLICY_DENIED"        # too many refused calls (the model keeps trying what it may not do)
    SYSTEM_FAILURE = "SYSTEM_FAILURE"      # provider error or a crash


ABNORMAL = {StopReason.BUDGET_EXHAUSTED, StopReason.NO_PROGRESS, StopReason.POLICY_DENIED, StopReason.SYSTEM_FAILURE}
