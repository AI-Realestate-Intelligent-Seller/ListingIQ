# Kept imported for the legacy safety test that traps this unmounted adapter.
import requests  # noqa: F401
from ..sms import service

def send_message(to: str, text: str, simulation: bool = False) -> dict:
    """Compatibility wrapper; the unmounted legacy route shares the safe sender."""
    return service.send_sms({
        'to': to,
        'text': text,
        'simulation_event_type': 'message.sent' if simulation else None,
    })
