"""Provider-independent SMS delivery failure classification."""

from dataclasses import dataclass


TELNYX_STOP_BLOCKED = '40300'


@dataclass(frozen=True)
class SmsFailure:
    category: str
    retryable: bool = False
    ambiguous: bool = False
    suppress_recipient: bool = False


def classify_sms_failure(*, provider_code: str | None = None,
                         http_status: int | None = None,
                         transport_ambiguous: bool = False) -> SmsFailure:
    """Classify a provider rejection without inspecting its display text."""
    code = str(provider_code or '').strip() or None
    if code == TELNYX_STOP_BLOCKED:
        return SmsFailure('recipient_opted_out', suppress_recipient=True)
    if transport_ambiguous:
        return SmsFailure('acceptance_unknown', ambiguous=True)
    if http_status == 429:
        return SmsFailure('rate_limited', retryable=True)
    if http_status in (408, 425) or (http_status is not None and 500 <= http_status < 600):
        return SmsFailure('provider_transient', retryable=True)
    if http_status is not None and 400 <= http_status < 500:
        return SmsFailure('provider_rejected')
    return SmsFailure('local_failure')
