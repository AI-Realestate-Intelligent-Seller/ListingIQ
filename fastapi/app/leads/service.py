"""Lead pool operations: import, filter, and hand leads to Bobbie.

The three right-hand columns of the pool — score, stage, last activity — are
system-owned. Stage in particular is *derived on read* from the lead's own
state, so it can never drift out of sync with the conversation it points at.
"""

from __future__ import annotations

from datetime import datetime
import random

from sqlalchemy import and_, func, not_, or_
from sqlalchemy.orm import Session

import json

from ..dashboard_metrics import UNSENT_MESSAGE_STATUSES
from ..integration_data.models import CombinedProperty
from ..models import (Campaign, Conversation, Lead, LeadEvent, Message, OutboundSmsJob,
                      User)
from ..tenancy import brokerage_user_ids, session_cache
from . import address as address_key
from . import contact_lists
from .catalog import SIGNALS, signal_label
from .importer import crm_tag_signals, normalize_phone, parse_upload, score_lead
from .location import STATE_LABELS, Location, parse as parse_location

# Ids per DELETE statement — comfortably under every driver's bind-parameter cap.
DELETE_CHUNK = 500


def validate_bounds(north: float | None, south: float | None,
                    east: float | None, west: float | None) -> None:
    """Validate an optional complete, non-antimeridian bounding box."""
    bounds = (north, south, east, west)
    if any(value is not None for value in bounds) and any(value is None for value in bounds):
        raise ValueError('north, south, east and west must be provided together.')
    if north is not None and not -90 <= north <= 90:
        raise ValueError('north must be between -90 and 90.')
    if south is not None and not -90 <= south <= 90:
        raise ValueError('south must be between -90 and 90.')
    if east is not None and not -180 <= east <= 180:
        raise ValueError('east must be between -180 and 180.')
    if west is not None and not -180 <= west <= 180:
        raise ValueError('west must be between -180 and 180.')
    if north is not None and south is not None and north < south:
        raise ValueError('north must be greater than or equal to south.')
    if east is not None and west is not None and east < west:
        raise ValueError('east must be greater than or equal to west.')


def validate_polygon(points: object) -> list[tuple[float, float]]:
    """Validate a client-drawn polygon represented as ``[[lat, lng], ...]``."""
    if not isinstance(points, list) or not 3 <= len(points) <= 200:
        raise ValueError('polygon must contain between 3 and 200 points.')
    result: list[tuple[float, float]] = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError('Each polygon point must be [latitude, longitude].')
        try:
            latitude, longitude = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            raise ValueError('Polygon coordinates must be numbers.')
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError('Polygon coordinates are outside valid latitude/longitude ranges.')
        result.append((latitude, longitude))
    if len(set(result)) < 3:
        raise ValueError('polygon must contain at least 3 distinct points.')
    return result


def _point_in_polygon(latitude: float, longitude: float,
                      polygon: list[tuple[float, float]]) -> bool:
    """Ray-casting containment with points on polygon edges included."""
    inside = False
    previous_lat, previous_lng = polygon[-1]
    for current_lat, current_lng in polygon:
        cross = ((longitude - previous_lng) * (current_lat - previous_lat)
                 - (latitude - previous_lat) * (current_lng - previous_lng))
        if (abs(cross) < 1e-10
                and min(previous_lat, current_lat) <= latitude <= max(previous_lat, current_lat)
                and min(previous_lng, current_lng) <= longitude <= max(previous_lng, current_lng)):
            return True
        if ((current_lat > latitude) != (previous_lat > latitude)):
            intersection = ((previous_lng - current_lng)
                            * (latitude - current_lat)
                            / (previous_lat - current_lat) + current_lng)
            if longitude < intersection:
                inside = not inside
        previous_lat, previous_lng = current_lat, current_lng
    return inside


def split_signals(lead: Lead) -> list[str]:
    return [key for key in (lead.signals or '').split(',') if key]


def backfill_crm_tag_signals(session: Session, apply: bool = False) -> dict:
    """Add Expired/FSBO/Cancelled from Lofty CRM tags to leads imported before they were read.

    Dry run unless `apply`. Leads already texted, or in a campaign that is no
    longer a draft, keep their signals so sent messages stay as they were.
    """
    sent_campaigns = {cid for (cid,) in session.query(Campaign.id)
                      .filter(Campaign.status != 'draft').all()}
    counts = {'checked': 0, 'updated': 0, 'skipped_already_contacted': 0, 'signals': {}}
    leads = (session.query(Lead)
             .filter(Lead.source == 'csv_import', Lead.details.like('%crm_tags%')).all())
    for lead in leads:
        counts['checked'] += 1
        current = split_signals(lead)
        added = [key for key in crm_tag_signals(lead_details(lead)) if key not in current]
        if not added:
            continue
        if lead.conversation_id or lead.campaign_id in sent_campaigns:
            counts['skipped_already_contacted'] += 1
            continue
        signals = current + added
        lead.signals = ','.join(signals)
        lead.score = score_lead(signals, bool(lead.phone), bool(lead.property_address))
        if lead.main_signal is None and len(signals) == 1:
            lead.main_signal, lead.main_signal_basis = signals[0], 'single_signal'
        counts['updated'] += 1
        for key in added:
            counts['signals'][key] = counts['signals'].get(key, 0) + 1
    if apply:
        session.commit()
    else:
        session.rollback()
    return counts


def lead_details(lead: Lead) -> dict:
    """The imported property attributes, or {} if there were none."""
    if not lead.details:
        return {}
    try:
        parsed = json.loads(lead.details)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    # Supplemental contact numbers are operational metadata, not property
    # attributes, so the details drawer must not render them as a house fact.
    parsed.pop('_phone_numbers', None)
    parsed.pop('_campaign_original', None)
    parsed.pop('_parent_lead_id', None)
    parsed.pop(contact_lists.EDITS, None)
    parsed.pop(contact_lists.FILE_IDENTITY, None)
    return parsed


def conversation_property_details(lead: Lead) -> dict:
    """Property facts Bobbie may use, excluding raw provider/contact evidence."""
    details = lead_details(lead)
    for key in (
        'contacts',
        'contact_match_metadata',
        'phones',
        '_imported_fields',
        'provider_property_details',
        'provider_sources',
        'distribution_run_id',
    ):
        details.pop(key, None)
    return details


def lead_phone_numbers(lead: Lead) -> list[dict]:
    """Every number shown for a lead, each with its own contact restriction."""
    stored: list[dict] = []
    if lead.details:
        try:
            parsed = json.loads(lead.details)
            candidates = parsed.get('_phone_numbers', []) if isinstance(parsed, dict) else []
        except ValueError:
            candidates = []
        if isinstance(candidates, list):
            for item in candidates:
                if not isinstance(item, dict) or not item.get('phone'):
                    continue
                phone = str(item['phone']).strip()
                if phone and all(row['phone'] != phone for row in stored):
                    row = {'phone': phone, 'dnc': bool(item.get('dnc'))}
                    if item.get('owner_name'):
                        row['owner_name'] = str(item['owner_name'])
                    for key in ('type', 'carrier', 'reachable',
                                'lookup_status', 'lookup_checked_at'):
                        if key in item:
                            row[key] = item[key]
                    stored.append(row)

    if lead.phone and all(row['phone'] != lead.phone for row in stored):
        stored.insert(0, {'phone': lead.phone, 'dnc': bool(lead.dnc)})
    elif lead.phone:
        for row in stored:
            if row['phone'] == lead.phone:
                row['dnc'] = bool(row['dnc'] or lead.dnc)
                break
    return stored


# An outbound job in one of these states is not finished with: it either still
# has to be sent or may yet turn out to have been. Named here rather than in
# `campaign` because the pool reads them too.
GROUPED_OUTREACH_STATUS = 'grouped_wait'
ACTIVE_OUTBOUND_STATUSES = (
    'awaiting_lookup', 'looking_up', 'queued', 'submitting',
    'retry_wait', 'accepted', 'uncertain', GROUPED_OUTREACH_STATUS,
)
# The subset that has not produced a message yet. 'accepted' and 'uncertain'
# are deliberately left out: by then the message row exists and is what the
# pool reads, so a broker who deletes the thread undoes the contact and gets
# the lead back, while the job row would keep it hidden for good.
PENDING_OUTBOUND_STATUSES = tuple(
    status for status in ACTIVE_OUTBOUND_STATUSES
    if status not in ('accepted', 'uncertain')
)


def contacted_phone_keys(session: Session, user: User) -> set[str]:
    """Every number this brokerage has already opened outreach with.

    Keyed on the number alone and never on the property, because one owner
    texted once is contacted however many properties they own: the same person
    usually arrives as several lead rows, one per address, and only the row
    that was actually texted carries the campaign. Reading the numbers instead
    keeps the other rows out of the pool too.

    A submission still on its way out counts, so a lead cannot reappear for
    the seconds before the message row exists. Deleting the thread, which the
    rest of the pool already treats as undoing the contact, brings the lead
    back: the messages go with it and no job row keeps it hidden.
    """
    cache = session_cache(session)
    key = ('contacted_phones', user.id)
    if key not in cache:
        scope = brokerage_user_ids(session, user)
        numbers = {contact for (contact,) in (
            session.query(Conversation.contact)
            .join(Message, Message.conversation_id == Conversation.id)
            .filter(Conversation.user_id.in_(scope),
                    Message.event_type == 'outreach.initial',
                    # A first message the carrier rejected is not contact, and
                    # the send already hands that lead back to the pool.
                    Message.status.notin_(UNSENT_MESSAGE_STATUSES))
            .distinct().all())}
        numbers.update(to_number for (to_number,) in (
            session.query(OutboundSmsJob.to_number)
            .filter(OutboundSmsJob.user_id.in_(scope),
                    OutboundSmsJob.status.in_(PENDING_OUTBOUND_STATUSES))
            .distinct().all()))
        cache[key] = {normalized for number in numbers
                      if (normalized := normalize_phone(number or ''))}
    return cache[key]


def lead_phone_keys(lead: Lead) -> set[str]:
    """Normalized form of every number the lead carries, for comparison."""
    return {normalized for row in lead_phone_numbers(lead)
            if (normalized := normalize_phone(row['phone']))}


def is_contacted_owner(lead: Lead, contacted: set[str]) -> bool:
    """True when outreach already exists against any number on this lead."""
    return bool(contacted) and bool(lead_phone_keys(lead) & contacted)


NON_MOBILE_STAGE = 'not_mobile'
# Confirmed non-mobile, but not hopeless: the number came back with the
# ambiguous "fixed line or mobile" type, or the lead has other numbers that
# were never looked up. Shown beside Not mobile, and campaignable with a warning.
MAYBE_MOBILE_STAGE = 'maybe_mobile'
NO_ADDRESS_STAGE = 'no_address'
# On a named contact list: the team calls or emails these, never a campaign.
DIRECT_CONTACT_STAGE = 'direct_contact'
AMBIGUOUS_LINE_TYPES = frozenset({'fixed line or mobile'})
# The two stages the Lead Pool's Unreachable view is made of. Neither can be
# texted as it stands, so both are kept out of the workable pool rather than
# padding it with rows every campaign would refuse.
UNREACHABLE_STAGES = (NON_MOBILE_STAGE, MAYBE_MOBILE_STAGE, NO_ADDRESS_STAGE)


def has_non_mobile_phone(lead: Lead) -> bool:
    """Telnyx confirmed the lead's current number is not a mobile (landline, VoIP, ...)."""
    line_type = (lead.phone_line_type or '').lower()
    return bool(lead.phone and line_type and line_type != 'mobile'
                and lead.phone_lookup_number == lead.phone)


def is_ambiguous_line_type(line_type: str | None) -> bool:
    return (line_type or '').strip().lower() in AMBIGUOUS_LINE_TYPES


def unchecked_alternate_phones(lead: Lead) -> list[str]:
    """The lead's other non-DNC numbers that no lookup has checked yet, in order."""
    current = normalize_phone(lead.phone or '')
    result: list[str] = []
    for row in lead_phone_numbers(lead):
        number = normalize_phone(row.get('phone') or '')
        if (not number or number == current or row.get('dnc')
                or row.get('lookup_status') or number in result):
            continue
        result.append(number)
    return result


def is_maybe_mobile(lead: Lead) -> bool:
    """A confirmed non-mobile lead that still has a realistic route to a mobile."""
    return has_non_mobile_phone(lead) and (
        is_ambiguous_line_type(lead.phone_line_type)
        or bool(unchecked_alternate_phones(lead))
    )


def pool_textable_filter():
    """SQL form of `not has_non_mobile_phone`: confirmed non-mobile leads stay out of the pool."""
    return or_(Lead.phone.is_(None), Lead.phone_line_type.is_(None),
               func.lower(Lead.phone_line_type) == 'mobile',
               Lead.phone_lookup_number.is_(None), Lead.phone_lookup_number != Lead.phone)


def pool_addressable_filter():
    """SQL form of 'has a property address' — what the opening message names."""
    return and_(Lead.property_address.isnot(None),
                func.trim(Lead.property_address) != '')


def unreachable_filter():
    """SQL form of the Unreachable view: no mobile line, or no address."""
    return or_(not_(pool_textable_filter()), not_(pool_addressable_filter()))


def derive_stage(lead: Lead, now: datetime | None = None) -> str:
    """Where this lead stands with us, in strict precedence."""
    if lead.dnc:
        return 'dnc'
    if contact_lists.is_listed(lead):
        # Before the thread check: a chat with a listed lead is not a campaign.
        return DIRECT_CONTACT_STAGE
    if lead.conversation_id is not None:
        return 'in_campaign'
    if not lead.phone:
        # Nothing can be sent without a number, however good the signals are.
        return 'needs_review'
    if has_non_mobile_phone(lead):
        # Listed under Unreachable; never back in the pool while the number is unchanged.
        return MAYBE_MOBILE_STAGE if is_maybe_mobile(lead) else NON_MOBILE_STAGE
    if not (lead.property_address or '').strip():
        # Bobbie's opening message names the property, so there is nothing to
        # send without one. The number is good, so this is a data gap the
        # broker can close and the lead returns to the pool when they do.
        return NO_ADDRESS_STAGE
    # A freshly imported lead used to sit at "New" for a day. It is the same
    # thing to everyone who reads it — contactable, not yet contacted — and the
    # split only ever delayed outreach, so there is one stage now.
    return 'ready'


def serialize(lead: Lead, now: datetime | None = None) -> dict:
    signals = split_signals(lead)
    details = lead_details(lead)

    def detail_value(*keys: str):
        for key in keys:
            if details.get(key) not in (None, ''):
                return details[key]
        return None

    return {
        'id': lead.id,
        'owner_name': lead.owner_name,
        'phone': lead.phone,
        'phone_numbers': lead_phone_numbers(lead),
        'phone_line_type': lead.phone_line_type,
        'property_address': lead.property_address,
        'area': lead.area,
        'latitude': lead.latitude,
        'longitude': lead.longitude,
        'geocoding_status': lead.geocoding_status,
        'geocoding_provider': lead.geocoding_provider,
        'source': lead.source,
        # Only the compact facts needed by a marker popup are included here;
        # the full imported payload remains available from the detail route.
        'property_type': detail_value('property_type', 'propertyType', 'Property Type'),
        'estimated_value': detail_value('estimated_value', 'estimatedValue', 'Estimated Value'),
        'listing_price': detail_value('listing_price', 'listingPrice', 'Listing Price'),
        'signals': [{'key': key, 'label': signal_label(key)} for key in signals],
        'main_signal': lead.main_signal,
        'main_signal_basis': lead.main_signal_basis,
        'score': lead.score,
        'outreach_reason': lead.outreach_reason,
        'stage': derive_stage(lead, now),
        'last_activity_at': lead.last_activity_at,
        # When Telnyx last checked the line type; the only activity a non-mobile lead has.
        'phone_lookup_at': lead.phone_lookup_at,
        'conversation_id': lead.conversation_id,
        'created_at': lead.created_at,
    }


def score_breakdown(lead: Lead) -> list[dict]:
    """Why this lead scores what it scores, in the order the points are added.

    The score is advisory, so showing its arithmetic is the honest thing to do:
    a broker can see it is a sum of signals and contactability, not a model.
    """
    parts = [{'label': signal_label(key), 'points': SIGNALS.get(key, ('', 0))[1]}
             for key in split_signals(lead)]
    if lead.phone:
        parts.append({'label': 'Phone number on file', 'points': 20})
    if lead.property_address:
        parts.append({'label': 'Property address on file', 'points': 10})
    return parts


def detail(session: Session, lead: Lead) -> dict:
    """Everything the details panel shows, including the linked conversation."""
    item = serialize(lead)
    item['refreshed_at'] = lead.refreshed_at
    item['details'] = lead_details(lead)
    item['score_breakdown'] = score_breakdown(lead)
    item['conversation'] = None

    if lead.conversation_id is not None:
        conversation = (session.query(Conversation)
                        .filter(Conversation.id == lead.conversation_id)
                        .first())
        if conversation is not None:
            latest = (session.query(Message)
                      .filter(Message.conversation_id == conversation.id)
                      .order_by(Message.created_at.desc(), Message.id.desc())
                      .first())
            item['conversation'] = {
                'id': conversation.id,
                'handled_by': conversation.handled_by,
                'lead_status': conversation.lead_status,
                'meeting_booked': bool(conversation.meeting_booked),
                'message_count': (session.query(Message)
                                  .filter(Message.conversation_id == conversation.id).count()),
                'latest_message': latest.text if latest else None,
                'latest_message_at': latest.created_at if latest else None,
            }
    return item


def lead_location(lead: Lead) -> Location:
    """Where a lead is, read back out of the address it was imported with."""
    return parse_location(lead.property_address, lead.area)


def _matches_search(lead: Lead, search: str, now: datetime) -> bool:
    """Search visible fields and the useful imported metadata behind a lead."""
    terms = [term.lower() for term in search.split() if term]
    if not terms:
        return True

    stage = derive_stage(lead, now)
    phones = lead_phone_numbers(lead)
    details = lead_details(lead)
    values = [
        str(lead.id),
        lead.owner_name or '',
        lead.phone or '',
        lead.property_address or '',
        lead.area or '',
        lead.outreach_reason or '',
        str(lead.score),
        stage,
        'do not contact dnc' if stage == 'dnc' else '',
        str(lead.conversation_id or ''),
        str(lead.campaign_id or ''),
        str(lead.last_activity_at or ''),
        str(lead.created_at or ''),
        ' '.join(f'{key} {signal_label(key)}' for key in split_signals(lead)),
        ' '.join(
            f"{item['phone']} {'do not contact dnc' if item['dnc'] else 'contactable'}"
            for item in phones
        ),
        json.dumps(details, ensure_ascii=False),
    ]
    haystack = ' '.join(values).lower()
    # Also make punctuation-insensitive phone/ID searches work naturally.
    compact = ''.join(character for character in haystack if character.isalnum())
    return all(term in haystack or ''.join(char for char in term if char.isalnum()) in compact
               for term in terms)


def _pool_locations(session: Session, user: User) -> list[Location]:
    """Every pool lead's location, cheaply — two columns, not whole rows.

    The filter menu and the town-to-ZIP crosswalk both need the *whole* pool,
    including the leads the current filters hide, so this deliberately ignores
    every filter.
    """
    return [parse_location(lead.property_address, lead.area) for lead in _pool_leads(session, user)]


def _pool_leads(session: Session, user: User) -> list[Lead]:
    """The whole unfiltered *workable* pool, read once per request.

    Leads that cannot be texted as they stand are not part of it: they are
    listed under Unreachable instead, and every campaign, experiment and
    individual message selects from here.

    The counts, the location menu and the town-to-ZIP crosswalk all need it, and
    each read is a round trip to the database.
    """
    cache = session_cache(session)
    key = ('pool_leads', user.id)
    if key not in cache:
        rows = (session.query(Lead)
                .filter(Lead.user_id.in_(brokerage_user_ids(session, user)),
                        Lead.campaign_id.is_(None), not_(contact_lists.listed_filter()),
                        pool_textable_filter(), pool_addressable_filter()).all())
        contacted = contacted_phone_keys(session, user)
        cache[key] = [lead for lead in rows if not is_contacted_owner(lead, contacted)]
    return cache[key]


def unreachable_leads(session: Session, user: User) -> list[Lead]:
    """The leads the Unreachable view holds: no mobile line, or no address.

    Read once per request like the pool itself, since the counts beside each
    filter and the rows under it both need the whole set.
    """
    cache = session_cache(session)
    key = ('unreachable_leads', user.id)
    if key not in cache:
        rows = (session.query(Lead)
                .filter(Lead.user_id.in_(brokerage_user_ids(session, user)),
                        Lead.campaign_id.is_(None), not_(contact_lists.listed_filter()),
                        unreachable_filter()).all())
        contacted = contacted_phone_keys(session, user)
        # An owner already in conversation is not unreachable, just done with.
        cache[key] = [lead for lead in rows if not is_contacted_owner(lead, contacted)]
    return cache[key]


def unreachable_facets(session: Session, user: User) -> dict:
    """Counts for the Unreachable filters, one per stage plus the total."""
    rows = unreachable_leads(session, user)
    stages: dict[str, int] = {stage: 0 for stage in UNREACHABLE_STAGES}
    now = datetime.utcnow()
    for lead in rows:
        stage = derive_stage(lead, now)
        if stage in stages:
            stages[stage] += 1
    return {'total': sum(stages.values()), 'stages': stages}


def pool_total(session: Session, user: User) -> int:
    """The exact unfiltered count shown in Lead Pool."""
    return len(_pool_leads(session, user))


def random_pool_lead_ids(session: Session, user: User, count: int) -> list[int]:
    """A non-repeating random sample from exactly what the Lead Pool can show."""
    rows = _pool_leads(session, user)
    return [lead.id for lead in random.sample(rows, min(count, len(rows)))]


def _city_states(locations: list[Location]) -> dict[str, str]:
    """Town -> the one state the pool ever pairs it with, where there is only one.

    A lead whose town came from the vendor's `area` column carries no state, and
    a town is identified by both. Rather than let "Mattoon" and "Mattoon, IL"
    sit in the menu as two towns, a stateless town is read as the stated one
    when the pool leaves no doubt which that is. Where there is doubt — a
    Springfield in two states — the stateless town stays separate, because
    guessing would file leads under a town they are not in.
    """
    seen: dict[str, set[str]] = {}
    for item in locations:
        if item.city_key and item.state:
            seen.setdefault(item.city_key, set()).add(item.state)
    return {key: next(iter(states)) for key, states in seen.items() if len(states) == 1}


def _city_id(item: Location, city_states: dict[str, str]) -> str:
    """Which town in the filter menu this lead belongs to, or '' for none."""
    if not item.city_key:
        return ''
    if item.state:
        return item.city_id
    return f'{item.city_key}|{city_states.get(item.city_key, "")}'


def _resolved_state(item: Location, city_id: str) -> str:
    """The state a lead is in, including the one its town implies.

    A lead with only an `area` of "Mattoon" has no state of its own, but once
    _city_states has settled that the pool's only Mattoon is in Illinois, it is
    in Illinois for the state filter too. Filing it under the town but not
    under the town's state would be two answers to one question.
    """
    if item.state:
        return item.state
    return city_id.split('|')[1] if '|' in city_id else ''


def _city_label(item: Location, city_id: str) -> str:
    """How a town reads in the menu: its own spelling, plus its state."""
    state = city_id.split('|')[1] if '|' in city_id else ''
    return f'{item.city}, {state}' if item.city and state else item.city


def _zips_for_cities(locations: list[Location], cities: set[str],
                     city_states: dict[str, str]) -> set[str]:
    """The ZIPs the pool has seen for these towns.

    This is what makes a town searchable when the leads in it do not agree on
    what to call it. One address says "Mattoon", the next says "Village of
    Mattoon" and a third names the county instead — but they share a ZIP, so
    picking the town finds all three. The pool is its own crosswalk; no postal
    database is involved, and none is needed, because a ZIP with no leads in it
    could not widen the result anyway.
    """
    if not cities:
        return set()
    return {item.postal for item in locations
            if item.postal and _city_id(item, city_states) in cities}


def _matches_location(item: Location, city_id: str, states: set[str], cities: set[str],
                      zips: set[str], city_zips: set[str]) -> bool:
    """AND across the three filters, OR within each one.

    Each filter stands on its own — a ZIP with no state selected is a perfectly
    good question — and they narrow each other when combined.
    """
    if states and _resolved_state(item, city_id) not in states:
        return False
    if cities and not (city_id in cities or (item.postal and item.postal in city_zips)):
        return False
    if zips and item.postal not in zips:
        return False
    return True


def list_leads(session: Session, user: User, search: str = '', signals: list[str] | None = None,
               stage: str = '', states: list[str] | None = None, cities: list[str] | None = None,
               zips: list[str] | None = None, north: float | None = None,
               south: float | None = None, east: float | None = None,
               west: float | None = None,
               polygon: list[tuple[float, float]] | None = None,
               addresses: list[str] | None = None, progress=None) -> list[dict]:
    """The brokerage's leads, filtered by text, signals, stage and location.

    Signal, stage and location filters run in Python: signals are a packed
    column, stage is derived and location is read back out of the address
    string, so none can be expressed as a portable SQL predicate. The pool is a
    per-brokerage working set, not a warehouse table.
    """
    validate_bounds(north, south, east, west)
    if polygon is not None:
        polygon = validate_polygon(polygon)
    # A lead in a campaign is shown under that campaign, not here: the pool is
    # what is still to be worked, and a row in both places is a row two people
    # can pick up at once. An owner already texted leaves the pool entirely —
    # see `is_contacted_owner` in the loop below, which also takes out the rows
    # for their *other* properties, since those never carried the campaign.
    #
    # Asking for one of the Unreachable stages turns the query around: those
    # rows are exactly what the workable pool filters out, so the view shows
    # them instead of showing nothing.
    query = (session.query(Lead)
             .filter(Lead.user_id.in_(brokerage_user_ids(session, user)),
                     Lead.campaign_id.is_(None), not_(contact_lists.listed_filter())))
    if stage in UNREACHABLE_STAGES:
        query = query.filter(unreachable_filter())
    else:
        query = query.filter(pool_textable_filter(), pool_addressable_filter())
    if None not in (north, south, east, west):
        query = query.filter(
            Lead.latitude.is_not(None),
            Lead.longitude.is_not(None),
            Lead.latitude >= south,
            Lead.latitude <= north,
            Lead.longitude >= west,
            Lead.longitude <= east,
        )
    if polygon:
        polygon_lats = [point[0] for point in polygon]
        polygon_lngs = [point[1] for point in polygon]
        query = query.filter(
            Lead.latitude.is_not(None),
            Lead.longitude.is_not(None),
            Lead.latitude >= min(polygon_lats),
            Lead.latitude <= max(polygon_lats),
            Lead.longitude >= min(polygon_lngs),
            Lead.longitude <= max(polygon_lngs),
        )
    now = datetime.utcnow()
    rows = query.order_by(Lead.score.desc(), Lead.id.desc()).all()
    total = len(rows)
    progress_step = max(total // 100, 1)
    if progress:
        progress(total, 0)
    wanted = {key for key in (signals or []) if key}
    want_states = {key for key in (states or []) if key}
    want_cities = {key for key in (cities or []) if key}
    want_zips = {key for key in (zips or []) if key}
    want_addresses = [value.strip().lower() for value in (addresses or []) if value.strip()]
    # Resolving a town needs the whole pool, so it is only read when a town or
    # a state is being filtered on — a state because a town can imply one.
    city_states: dict[str, str] = {}
    city_zips: set[str] = set()
    if want_cities or want_states:
        locations = _pool_locations(session, user)
        city_states = _city_states(locations)
        city_zips = _zips_for_cities(locations, want_cities, city_states)

    contacted = contacted_phone_keys(session, user)
    result = []
    for index, lead in enumerate(rows, start=1):
        if progress and (index == 1 or (index - 1) % progress_step == 0):
            progress(total, index - 1)
        if is_contacted_owner(lead, contacted):
            continue
        if (polygon and not _point_in_polygon(
                float(lead.latitude), float(lead.longitude), polygon)):
            continue
        if not _matches_search(lead, search, now):
            continue
        if want_addresses and not any(
                value in (lead.property_address or '').lower() for value in want_addresses):
            continue
        if wanted and not wanted.issubset(set(split_signals(lead))):
            continue
        if want_states or want_cities or want_zips:
            item = lead_location(lead)
            if not _matches_location(item, _city_id(item, city_states), want_states,
                                     want_cities, want_zips, city_zips):
                continue
        item = serialize(lead, now)
        if stage and item['stage'] != stage:
            continue
        result.append(item)
    if progress:
        progress(total, total)
    return result


def map_summary(leads: list[dict]) -> dict:
    """Counts for the current combined filter set, including geocoding state."""
    return {
        'mappable_count': sum(
            item['latitude'] is not None and item['longitude'] is not None for item in leads),
        'pending_count': sum(
            item['geocoding_status'] in {'pending', 'processing'} for item in leads),
        'failed_count': sum(
            item['geocoding_status'] in {'failed', 'invalid_address'} for item in leads),
    }


def location_facets(session: Session, user: User, states: list[str] | None = None,
                    cities: list[str] | None = None, zips: list[str] | None = None) -> dict:
    """The location filter menu: which states, towns and ZIPs the pool holds.

    Each list is counted with the *other* two filters applied but not its own.
    That is what makes the controls dependent without making them modal —
    choosing Illinois narrows the town list to Illinois towns, while the state
    list still shows every state, so the choice can be changed rather than
    only undone.

    A selection is always listed even when nothing matches it any more, at a
    count of zero. Dropping it out of the menu would leave a filter in force
    with no visible way to lift it.
    """
    want_states = {key for key in (states or []) if key}
    want_cities = {key for key in (cities or []) if key}
    want_zips = {key for key in (zips or []) if key}

    locations = _pool_locations(session, user)
    city_states = _city_states(locations)
    city_zips = _zips_for_cities(locations, want_cities, city_states)

    state_counts: dict[str, int] = {}
    city_counts: dict[str, int] = {}
    city_labels: dict[str, str] = {}
    zip_counts: dict[str, int] = {}
    zip_towns: dict[str, set[str]] = {}

    for item in locations:
        city_id = _city_id(item, city_states)
        label = _city_label(item, city_id)
        state = _resolved_state(item, city_id)
        if state and _matches_location(item, city_id, set(), want_cities, want_zips, city_zips):
            state_counts[state] = state_counts.get(state, 0) + 1
        if city_id and _matches_location(item, city_id, want_states, set(), want_zips, city_zips):
            city_counts[city_id] = city_counts.get(city_id, 0) + 1
            city_labels.setdefault(city_id, label)
        if item.postal and _matches_location(item, city_id, want_states, want_cities, set(), city_zips):
            zip_counts[item.postal] = zip_counts.get(item.postal, 0) + 1
            # A ZIP can span towns, so retain every locality represented in
            # the pool rather than making the first imported row look
            # authoritative. The ZIP remains one filter and its count covers
            # every matching lead regardless of which locality name it uses.
            if label:
                zip_towns.setdefault(item.postal, set()).add(label)

    for key in want_states:
        state_counts.setdefault(key, 0)
    for key in want_cities:
        city_counts.setdefault(key, 0)
        city_labels.setdefault(key, key.split('|')[0].title())
    for key in want_zips:
        zip_counts.setdefault(key, 0)

    def ranked(counts: dict[str, int], label: dict[str, str] | None = None) -> list[dict]:
        # Busiest first, then alphabetical: the menu opens on where the work is.
        return [{'key': key, 'label': (label or {}).get(key, key), 'count': counts[key]}
                for key in sorted(counts, key=lambda key: (-counts[key],
                                                           (label or {}).get(key, key).lower()))]

    return {
        'states': ranked(state_counts, {code: STATE_LABELS.get(code, code) for code in state_counts}),
        'cities': ranked(city_counts, city_labels),
        'zips': ranked(zip_counts, {
            code: (f'{code} · {" / ".join(sorted(zip_towns[code]))}'
                   if code in zip_towns else code)
            for code in zip_counts
        }),
    }


def facets(session: Session, user: User) -> dict:
    """Counts per signal and per stage across the brokerage's pool.

    Counts what the pool shows, so leads held by a campaign are excluded here
    exactly as they are in `list_leads`.
    """
    now = datetime.utcnow()
    signal_counts: dict[str, int] = {}
    stage_counts: dict[str, int] = {}
    total = 0
    for lead in _pool_leads(session, user):
        total += 1
        for key in split_signals(lead):
            signal_counts[key] = signal_counts.get(key, 0) + 1
        stage = derive_stage(lead, now)
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
    return {'total': total, 'signals': signal_counts, 'stages': stage_counts}


def _import_report(rows: list[dict], meta: dict, total: int, duplicates: int,
                   warnings: list[str]) -> dict:
    """The dry-run answer the import dialog shows."""
    return {
        'rows': rows,
        'columns': meta['columns'],
        'mapping': meta['mapping'],
        'signal_columns': meta['signal_columns'],
        'worksheets': meta.get('worksheets', []),
        'selected_sheet': meta.get('selected_sheet'),
        'contact_list': bool(meta.get('contact_list')),
        'total_rows': total,
        'importable': len(rows),
        'duplicate_count': duplicates,
        'warnings': warnings,
        'sample': [
            {
                'owner_name': row['owner_name'],
                'phone': row['phone'],
                'property_address': row['property_address'],
                'area': row['area'],
                'signals': [signal_label(key) for key in row['signals']],
                'outreach_reason': row.get('outreach_reason'),
                'details': row.get('details') or {},
            }
            for row in rows[:5]
        ],
    }


def analyze_upload(session: Session, user: User, content: bytes, filename: str,
                   overrides: dict[str, str] | None = None,
                   mapping_confirmed: bool = True,
                   sheet_name: str = '',
                   contact_list: bool | None = False) -> dict:
    """What this file would do, without writing anything.

    A property is one lead even when its address formatting changes. The same
    phone may appear on multiple leads when it belongs to multiple properties.
    Phone is only the fallback identity for rows without a usable address.

    A file for a named contact list (`contact_list`; None detects one) skips all
    of that: every reachable row counts, and saving matches it to the list.
    """
    # CSV preview must not guess which vendor column represents the property.
    # Before the user confirms that choice, show every readable row and defer
    # duplicate removal. An explicit blank mapping means "no address" and uses
    # phone fallback once confirmed.
    parse_overrides = overrides
    if not mapping_confirmed:
        parse_overrides = {**(overrides or {}), 'property_address': ''}
    rows, warnings, meta = parse_upload(
        content, filename, parse_overrides, sheet_name, contact_list)
    if meta['contact_list']:
        if parse_overrides is not overrides:
            # Read again with its address column, which this path never holds back.
            rows, warnings, meta = parse_upload(content, filename, overrides, sheet_name, True)
        return _import_report(rows, meta, len(rows), 0, warnings)
    readable_count = len(rows)

    def identity(phone: str | None, address: str | None) -> tuple[str, str] | None:
        property_key = address_key.canonical(address)
        if property_key:
            return ('property', property_key)
        normalized_phone = normalize_phone(phone or '')
        return ('phone', normalized_phone) if normalized_phone else None

    existing_keys: set[tuple[str, str]] = set()
    existing_leads = (session.query(Lead.phone, Lead.property_address)
                      .filter(Lead.user_id.in_(brokerage_user_ids(session, user)),
                              not_(contact_lists.listed_filter()))
                      .all())
    for phone, property_address in existing_leads:
        key = identity(phone, property_address)
        if key:
            existing_keys.add(key)

    if not mapping_confirmed:
        return _import_report(rows, meta, readable_count, 0, warnings)

    unique_rows: list[dict] = []
    seen_keys = set(existing_keys)
    duplicate_count = 0
    for row in rows:
        key = identity(row.get('phone'), row.get('property_address'))
        if key and key in seen_keys:
            duplicate_count += 1
            continue
        unique_rows.append(row)
        if key:
            seen_keys.add(key)
    rows = unique_rows
    if duplicate_count:
        label = 'row was' if duplicate_count == 1 else 'rows were'
        warnings.insert(
            0,
            f'{duplicate_count} duplicate {label} skipped because the property or phone already exists.',
        )

    return _import_report(rows, meta, readable_count, duplicate_count, warnings)


# Rows per INSERT batch. A vendor list can run to six figures, and one flush of
# that size is far slower than a handful of batches.
IMPORT_CHUNK = 1000


def import_file(session: Session, user: User, content: bytes, filename: str,
                limit: int = 0, overrides: dict[str, str] | None = None,
                sheet_name: str = '', list_name: str = '') -> dict:
    """Add a CSV or XLSX to the broker's pool, one lead per readable row.

    `limit` caps how many new, non-duplicate rows are taken (0 means all).
    Property matching is brokerage-wide, so HOB and broker imports cannot add
    the same property twice. A shared phone may still create separate leads for
    separate properties.

    With `list_name` the rows go to that contact list instead of the pool.
    """
    report = analyze_upload(
        session, user, content, filename, overrides, sheet_name=sheet_name,
        contact_list=bool(list_name))
    rows = report['rows']
    if not rows:
        return {'created': 0, 'total_rows': report['total_rows'], 'warnings': report['warnings']}

    if limit and limit > 0:
        rows = rows[:limit]

    if list_name:
        return {**contact_lists.save(session, user, list_name, rows),
                'total_rows': report['total_rows'], 'warnings': report['warnings']}

    now = datetime.utcnow()
    for start in range(0, len(rows), IMPORT_CHUNK):
        session.bulk_insert_mappings(Lead, [
            {
                'user_id': user.id,
                'owner_name': row['owner_name'],
                'phone': row['phone'],
                'property_address': row['property_address'],
                'area': row['area'],
                'signals': ','.join(row['signals']),
                'main_signal': row['signals'][0] if len(row['signals']) == 1 else None,
                'main_signal_basis': 'single_signal' if len(row['signals']) == 1 else None,
                'outreach_reason': row.get('outreach_reason'),
                'details': json.dumps(row['details']) if row.get('details') else None,
                'score': row['score'],
                'source': 'csv_import',
                'dnc': bool(row.get('dnc')),
                'created_at': now,
                'refreshed_at': now,
            }
            for row in rows[start:start + IMPORT_CHUNK]
        ])
    # One transaction for the entire file is both faster and atomic: a failed
    # 10,000-row import never leaves a partially imported list behind.
    session.commit()

    return {'created': len(rows), 'total_rows': report['total_rows'],
            'warnings': report['warnings']}


# What Bobbie says she is calling about, per signal. Keeping this factual
# matters: she is only allowed to state what the record actually shows.
_REASON_BY_SIGNAL: dict[str, str] = {
    'expired': 'The property appears to have come off the market without a recorded sale',
    'fsbo': 'The property appears to be listed for sale by the owner',
    'pre_foreclosure': 'Public records show a pre-foreclosure filing on the property',
    'tax_delinquent': 'Public records show delinquent property taxes',
    'probate': 'The property appears in probate records',
    'divorce': 'Public records suggest the property may be part of a change in ownership',
    'vacant': 'The property appears to be vacant',
    'absentee_owner': 'Records show the owner lives at a different address',
    'high_equity': 'Public records suggest the property carries significant equity',
}

FALLBACK_REASON = 'I came across the property while reviewing records in the area'


def predefined_reason(signal: str | None) -> str:
    """Grounded catalog wording for one canonical signal, or blank."""
    return _REASON_BY_SIGNAL.get(signal or '', '')


def outreach_reason(lead: Lead, override: str = '') -> str:
    """The one sentence Bobbie uses to explain why she reached out.

    A reason shipped with the lead wins over the generic per-signal wording:
    the vendor knows what the record actually shows.
    """
    if (override or '').strip():
        return override.strip()
    if (lead.outreach_reason or '').strip():
        return lead.outreach_reason.strip().rstrip('.')
    for key in split_signals(lead):
        if key in _REASON_BY_SIGNAL:
            return _REASON_BY_SIGNAL[key]
    return FALLBACK_REASON


def delete_leads(session: Session, user: User, lead_ids: list[int]) -> int:
    """Remove leads from this broker's pool. Ids that are not theirs are ignored.

    The ids are chunked because an IN clause is one bind parameter per id and
    every database caps those (SQLite historically at 999). Selecting a whole
    pool of several thousand leads has to work.

    The linked conversation is deliberately left alone: a thread Bobbie has
    already opened is a record of contact, not pool clutter.
    """
    unique = list(dict.fromkeys(lead_ids))
    scope = brokerage_user_ids(session, user)
    deleted = 0
    for start in range(0, len(unique), DELETE_CHUNK):
        owned = [lead_id for (lead_id,) in (
            session.query(Lead.id)
            .filter(Lead.user_id.in_(scope),
                    Lead.id.in_(unique[start:start + DELETE_CHUNK]))
            .all())]
        if not owned:
            continue
        detach_lead_references(session, owned)
        deleted += (session.query(Lead)
                    .filter(Lead.id.in_(owned))
                    .delete(synchronize_session=False))
    if deleted:
        session.commit()
    return int(deleted)


def detach_lead_references(session: Session, lead_ids: list[int]) -> None:
    """Clear rows that point at leads about to be deleted.

    Postgres enforces these foreign keys (without ON DELETE), so deleting a lead
    that still has any of them fails. The timeline events belong to the lead and
    go with it; an integration record outlives the lead and only loses the link.
    """
    (session.query(LeadEvent)
     .filter(LeadEvent.lead_id.in_(lead_ids))
     .delete(synchronize_session=False))
    (session.query(CombinedProperty)
     .filter(CombinedProperty.lead_id.in_(lead_ids))
     .update({CombinedProperty.lead_id: None}, synchronize_session=False))


def sync_activity(session: Session, user_ids: list[int]) -> None:
    """Refresh last-activity and DNC from the conversations leads point at.

    Takes the brokerage's account ids rather than one, so a lead imported by a
    teammate is refreshed too.
    """
    # One round trip: each lead with its conversation (if it still exists) and
    # the time of that conversation's latest message.
    latest = (session.query(Message.conversation_id.label('conversation_id'),
                            func.max(Message.created_at).label('created_at'))
              .filter(Message.conversation_id.in_(
                  session.query(Lead.conversation_id)
                  .filter(Lead.user_id.in_(user_ids), Lead.conversation_id.isnot(None))))
              .group_by(Message.conversation_id)
              .subquery())
    rows = (session.query(Lead, Conversation.id, Conversation.dnc_alert, latest.c.created_at)
            .outerjoin(Conversation, Conversation.id == Lead.conversation_id)
            .outerjoin(latest, latest.c.conversation_id == Lead.conversation_id)
            .filter(Lead.user_id.in_(user_ids), Lead.conversation_id.isnot(None))
            .all())
    changed = False
    for lead, conversation_id, dnc_alert, latest_at in rows:
        if conversation_id is None:
            # The broker deleted the thread, so the contact is undone: the lead
            # leaves its campaign as well as the thread. Clearing only the
            # conversation would leave it hidden from the pool and listed under
            # a campaign that no longer has a message for it — workable from
            # nowhere. The campaign's own counts read from the messages, which
            # went with the thread.
            lead.conversation_id = None
            lead.campaign_id = None
            changed = True
            continue
        if latest_at is not None and lead.last_activity_at != latest_at:
            lead.last_activity_at = latest_at
            changed = True
        if dnc_alert and not lead.dnc:
            lead.dnc = True
            changed = True
    # Committing only real changes keeps a read-only page load from writing.
    if changed:
        session.commit()
