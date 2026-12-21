"""Named contact lists: leads the team contacts directly, kept out of the Lead Pool.

A broker names the list when importing a file, so a list can hold leads from any
source. The name lives in `Lead.source` as "list:<name>", which is what keeps
these leads out of the pool, its counts and AI replies. The team can still pick
them for a campaign, which then holds them: like a pool lead, a listed lead is
shown on its list or in its campaign, never both.

`save` is the one way leads get into a list. It takes the same records the file
importer produces, so another source (a webhook, say) only has to build them.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import case, func, not_, or_
from sqlalchemy.orm import Session

from ..models import Conversation, Lead, Message, User
from ..tenancy import brokerage_user_ids
from . import address as address_key
from .importer import SOURCE_COLUMNS, column_named, normalize_phone, score_lead

SOURCE_PREFIX = 'list:'
# Lead.source holds 50 characters.
MAX_NAME_LENGTH = 50 - len(SOURCE_PREFIX)

# What the team may correct on a listed lead. Corrections are kept in the lead's
# details under EDITS, so importing the file again does not undo them.
EDITABLE_FIELDS = ('owner_name', 'phone', 'email', 'client_type', 'property_address', 'area', 'briefing')
EDITS = '_edits'
# Who the lead was in its file, so a corrected phone still matches on re-import.
FILE_IDENTITY = '_file_identity'


def is_listed(lead: Lead) -> bool:
    return (lead.source or '').startswith(SOURCE_PREFIX)


def listed_filter():
    """SQL form of `is_listed`."""
    return Lead.source.startswith(SOURCE_PREFIX, autoescape=True)


def _leads(session: Session, user: User):
    return session.query(Lead).filter(
        Lead.user_id.in_(brokerage_user_ids(session, user)), listed_filter())


def summaries(session: Session, user: User) -> list[dict]:
    """Every list the brokerage has, with how many leads no campaign holds.

    A list whose leads are all in campaigns still exists, with a count of 0.
    """
    available = func.count(case((Lead.campaign_id.is_(None), Lead.id)))
    rows = (_leads(session, user).with_entities(Lead.source, available)
            .group_by(Lead.source).order_by(Lead.source).all())
    return [{'name': source[len(SOURCE_PREFIX):], 'count': count} for source, count in rows]


def _source_for(session: Session, user: User, name: str) -> str:
    """The stored source for a list name, reusing an existing list's spelling."""
    cleaned = ' '.join((name or '').split())
    if not cleaned:
        raise ValueError('Give the list a name.')
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f'Keep the list name under {MAX_NAME_LENGTH + 1} characters.')
    for existing in summaries(session, user):
        if existing['name'].lower() == cleaned.lower():
            cleaned = existing['name']
    return SOURCE_PREFIX + cleaned


def _details(lead: Lead) -> dict:
    try:
        parsed = json.loads(lead.details or '{}')
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def client_type(lead: Lead) -> str | None:
    """What a listed lead is (Buyer, Seller...); None for every other lead."""
    return _details(lead).get('client_type') or None if is_listed(lead) else None


def client_types(leads) -> dict[int, str]:
    """The client type of each listed lead in a Lead query, by lead ID."""
    typed = {lead.id: client_type(lead) for lead in leads.filter(listed_filter())
             .with_entities(Lead.id, Lead.source, Lead.details)}
    return {lead_id: kind for lead_id, kind in typed.items() if kind}


def _identity(phone: str | None, address: str | None, details: dict) -> tuple[str, str] | None:
    """Who a record is: the source's own ID, else phone, else email, else address.

    Unlike the pool, never the address first: two buyers may have viewed one home.
    """
    if details.get('external_id'):
        return 'id', str(details['external_id'])
    if normalize_phone(phone or ''):
        return 'phone', normalize_phone(phone or '')
    if details.get('emails'):
        return 'email', details['emails'][0].lower()
    property_key = address_key.canonical(address)
    return ('address', property_key) if property_key else None


def _set_fields(lead: Lead, values: dict) -> None:
    """Write corrected values to wherever each field is stored."""
    details = _details(lead)
    for field, value in values.items():
        if field == 'email':
            others = (details.get('emails') or [])[1:]
            details['emails'] = [item for item in (value, *others) if item]
        elif field == 'client_type':
            details['client_type'] = value
        elif field == 'briefing':
            details['_imported_fields'] = {**(details.get('_imported_fields') or {}), 'Briefing': value}
        else:
            if field == 'phone':
                details['_phone_numbers'] = [
                    row for row in details.get('_phone_numbers') or []
                    if row.get('phone') not in (lead.phone, value)]
            setattr(lead, field, value)
    lead.score = score_lead([key for key in (lead.signals or '').split(',') if key],
                            bool(lead.phone), bool(lead.property_address))
    lead.details = json.dumps(details)


def update(session: Session, lead: Lead, changes: dict) -> dict:
    """Correct one listed lead. Raises ValueError when a value cannot be used."""
    values = {field: (value or '').strip() or None for field, value in changes.items()}
    if values.get('phone'):
        phone = normalize_phone(values['phone'])
        if not phone:
            raise ValueError('That is not a usable phone number.')
        values['phone'] = phone
    if values.get('email') and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', values['email']):
        raise ValueError('That is not a valid email address.')
    current = _contact(lead)
    values = {field: value for field, value in values.items() if value != current[field]}
    if not values:
        return current
    after = {**current, **values}
    if not (after['phone'] or after['email'] or after['property_address']):
        raise ValueError('Keep at least a phone, an email or an address.')

    before = _details(lead)
    identity = before.get(FILE_IDENTITY) or _identity(lead.phone, lead.property_address, before)
    if 'phone' in values:
        # The thread belongs to the old number.
        lead.conversation_id = None
    _set_fields(lead, values)
    lead.details = json.dumps({
        **_details(lead), FILE_IDENTITY: identity,
        EDITS: {**(before.get(EDITS) or {}), **values}})
    session.commit()
    return _contact(lead)


def _thread_for(session: Session, user: User, phone: str | None) -> Conversation | None:
    if not phone:
        return None
    return (session.query(Conversation)
            .filter(Conversation.contact == phone,
                    Conversation.user_id.in_(brokerage_user_ids(session, user)))
            .order_by(Conversation.id).first())


def open_chat(session: Session, user: User, lead: Lead) -> int:
    """The lead's text thread, created if needed. Sends nothing; the AI stays off."""
    if lead.dnc:
        raise ValueError('This lead is marked do not contact.')
    if not lead.phone:
        raise ValueError('This lead has no phone number.')
    thread = _thread_for(session, user, lead.phone)
    if thread is None:
        thread = Conversation(
            contact=lead.phone, user_id=user.id, name=lead.owner_name,
            property_address=lead.property_address,
            property_key=address_key.canonical(lead.property_address) or None,
            ai_enabled=False, recipient_ai_enabled=False, handled_by='broker',
            created_at=datetime.utcnow())
        session.add(thread)
        session.flush()
    lead.conversation_id = thread.id
    session.commit()
    return thread.id


def release_empty_chats(session: Session, leads: list[Lead]) -> None:
    """Unlink listed leads from threads opened but never written in.

    Looking at a chat is not contact, so it must not keep a lead out of a
    campaign. The campaign reuses the same thread when it sends.
    """
    linked = [lead for lead in leads if is_listed(lead) and lead.conversation_id is not None]
    if not linked:
        return
    written = {row[0] for row in session.query(Message.conversation_id).filter(
        Message.conversation_id.in_({lead.conversation_id for lead in linked})).distinct()}
    for lead in linked:
        if lead.conversation_id not in written:
            lead.conversation_id = None
    session.commit()


def get(session: Session, user: User, lead_id: int) -> Lead | None:
    """One listed lead of this brokerage, or None."""
    return _leads(session, user).filter(Lead.id == lead_id).first()


def save(session: Session, user: User, name: str, records: list[dict]) -> dict:
    """Add records to a list, updating the leads it already holds."""
    source = _source_for(session, user, name)
    known = {}
    for lead in _leads(session, user).filter(Lead.source == source):
        held = _details(lead)
        known[_identity(lead.phone, lead.property_address, held)] = lead
        if held.get(FILE_IDENTITY):
            known[tuple(held[FILE_IDENTITY])] = lead
    now = datetime.utcnow()
    seen = set()
    created = updated = 0
    for record in records:
        details = record.get('details') or {}
        key = _identity(record['phone'], record['property_address'], details)
        if key is None or key in seen:
            continue
        seen.add(key)
        lead = known.get(key)
        if lead is None:
            lead = Lead(user_id=user.id, source=source, dnc=False, created_at=now)
            session.add(lead)
            created += 1
        else:
            updated += 1
        held = _details(lead)
        lead.owner_name = record['owner_name']
        lead.phone = record['phone']
        lead.property_address = record['property_address']
        lead.area = record['area']
        lead.signals = ','.join(record['signals'])
        lead.outreach_reason = record.get('outreach_reason')
        lead.details = json.dumps(details) if details else None
        lead.score = record['score']
        if held.get(EDITS):
            _set_fields(lead, held[EDITS])
            lead.details = json.dumps({
                **_details(lead), EDITS: held[EDITS], FILE_IDENTITY: held.get(FILE_IDENTITY)})
        # An opt-out already on file is never undone by a newer file.
        lead.dnc = bool(lead.dnc or record.get('dnc'))
        lead.refreshed_at = now
    session.commit()
    return {'created': created, 'updated': updated, 'list_name': source[len(SOURCE_PREFIX):]}


def contacts(session: Session, user: User, name: str) -> list[dict]:
    """One list's leads that no campaign holds, newest first."""
    leads = (_leads(session, user)
             .filter(Lead.source == SOURCE_PREFIX + name, Lead.campaign_id.is_(None))
             .order_by(Lead.created_at.desc(), Lead.id.desc()).all())
    # Someone may already have a thread that was not opened from this list.
    # Only threads with messages count: opening one to look is not a chat.
    threads = {contact: (thread_id, latest) for thread_id, contact, latest in (
        session.query(Conversation.id, Conversation.contact, func.max(Message.created_at))
        .join(Message, Message.conversation_id == Conversation.id)
        .filter(Conversation.user_id.in_(brokerage_user_ids(session, user)))
        .group_by(Conversation.id, Conversation.contact)
        .order_by(Conversation.id.desc()))}
    rows = []
    for lead in leads:
        thread_id, latest = threads.get(lead.phone, (None, None))
        rows.append({**_contact(lead), 'conversation_id': thread_id, 'last_activity_at': latest})
    return rows


def _contact(lead: Lead) -> dict:
    details = _details(lead)
    imported = details.get('_imported_fields') or {}
    return {
        'id': lead.id,
        'owner_name': lead.owner_name,
        'phone': lead.phone,
        'email': next(iter(details.get('emails') or []), None),
        'client_type': details.get('client_type'),
        'property_address': lead.property_address,
        'viewed_listing': imported.get('Viewed Listing'),
        'area': lead.area,
        'briefing': imported.get('Briefing'),
        'dnc': bool(lead.dnc),
        'inquiry_source': imported.get(column_named(list(imported), SOURCE_COLUMNS)),
        'conversation_id': lead.conversation_id,
        'last_activity_at': lead.last_activity_at,
        'created_at': lead.created_at,
        'refreshed_at': lead.refreshed_at,
    }


def is_direct_contact(session: Session, contact: str, user: User) -> bool:
    """True when this number belongs to someone on a list, so the AI must stay off.

    Someone who is also a pool lead with a running conversation keeps it.
    """
    phone = normalize_phone(contact or '')
    if not phone:
        return False
    # Supplemental numbers live in the details JSON (see importer._read_rows).
    listed = _leads(session, user).filter(or_(
        Lead.phone == phone, Lead.details.contains(f'"phone": "{phone}"', autoescape=True)))
    if listed.first() is None:
        return False
    return (session.query(Lead.id)
            .join(Conversation, Conversation.id == Lead.conversation_id)
            .filter(Conversation.contact == contact, not_(listed_filter()),
                    Conversation.user_id.in_(brokerage_user_ids(session, user)))
            .first()) is None
