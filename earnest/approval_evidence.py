"""Stable, structured descriptions for the gateway's additive decision export."""

_MESSAGES = {
    "account": "Agent funding available for this merchant is insufficient.",
    "above_approval_threshold": "The amount exceeds the automatic approval threshold.",
    "above_tier_cap": "The amount exceeds the agent's spending tier cap.",
    "agent_asked_first": "The agent asked for a review before acting.",
    "awaiting_second_approval": "Another eligible reviewer must approve.",
    "category_not_allowed": "This category is not permitted by the mandate.",
    "cheaper_elsewhere": "A lower price was found elsewhere.",
    "hard_rule": "The request conflicts with a hard spending rule.",
    "high_risk_category": "The category requires closer review.",
    "low_confidence": "Purchase confidence is below the user's threshold.",
    "mandate_expired": "The mandate deadline passed.",
    "mandate_requires_approval": "The mandate requires explicit approval.",
    "merchant_blocked": "The mandate blocks this merchant.",
    "new_merchant": "The agent has no established purchase history with this merchant.",
    "over_budget": "The request would exceed the mandate budget.",
    "receipt_mock_only": "The provided receipt breakdown is available only in test mode.",
    "receipt_total_mismatch": "The receipt parts do not add up to the requested amount.",
    "return_policy_unknown": "A return policy could not be verified.",
    "shadow_mode": "The request was evaluated without issuing a credential.",
    "unknown_mandate": "No mandate was found for the request.",
    "user_approved": "The reviewer approved the request.",
    "user_denied": "The reviewer declined the request.",
    "within_mandate_and_tier": "The request is within the mandate and agent tier.",
}


def reason_details(reasons: list[str]) -> list[dict[str, str]]:
    """Keep rule parameters out of the stable code; existing reasons remain available."""
    return [{"code": reason.partition(":")[0],
             "message": _MESSAGES.get(reason.partition(":")[0],
                                      reason.partition(":")[0].replace("_", " ").capitalize() + ".")}
            for reason in reasons]
