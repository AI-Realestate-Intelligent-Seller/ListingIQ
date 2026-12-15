"""Recipient-level SMS suppression shared by every outbound workflow."""

import re

from ..models import Conversation, Lead


def _phone_key(value: str | None) -> str:
    digits = re.sub(r'\D', '', str(value or ''))
    # ListingIQ currently sends to North American numbers. Historical imports
    # contain both +1 E.164 and ten-digit display forms for the same owner.
    return digits[-10:] if len(digits) >= 10 else digits


def recipient_is_suppressed(session, phone: str) -> bool:
    key = _phone_key(phone)
    if not key:
        return False
    conversations = session.query(Conversation).filter(
        (Conversation.dnc_alert.is_(True)) | (Conversation.lead_status == 'dnc')
    ).all()
    if any(_phone_key(row.contact) == key for row in conversations):
        return True
    leads = session.query(Lead).filter(Lead.dnc.is_(True)).all()
    return any(_phone_key(row.phone) == key for row in leads)


def suppress_recipient(session, phone: str) -> tuple[int, int]:
    """Persist STOP suppression on every duplicate thread and lead row."""
    key = _phone_key(phone)
    if not key:
        return 0, 0
    conversations = session.query(Conversation).all()
    leads = session.query(Lead).all()
    matched_conversations = [row for row in conversations if _phone_key(row.contact) == key]
    matched_leads = [row for row in leads if _phone_key(row.phone) == key]
    for row in matched_conversations:
        row.dnc_alert = True
        row.lead_status = 'dnc'
        row.ai_enabled = False
        row.handled_by = 'broker'
        row.next_followup_at = None
        session.add(row)
    for row in matched_leads:
        row.dnc = True
        session.add(row)
    session.commit()
    return len(matched_conversations), len(matched_leads)
