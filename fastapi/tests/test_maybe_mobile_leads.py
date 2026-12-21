"""'May not be mobile' leads, and trying a lead's other numbers after a landline."""

import json

import pytest

from app.leads import campaign as campaign_service
from app.leads import service as lead_service
from app.models import Campaign, Lead, OutboundSmsJob
from app.sms import service as sms_service
from app.sms.number_lookup import NumberLookupResult

BROKER = 'maybemobile@example.com'
A, B, C = '+13125550401', '+13125550402', '+13125550403'


def _numbers(*rows):
    return json.dumps({'_phone_numbers': [dict(row) for row in rows]})


def _landline_lead(**extra):
    """A lead whose main number Telnyx already confirmed as a fixed line."""
    values = {
        'phone': A, 'phone_line_type': 'fixed line', 'phone_lookup_number': A,
        'property_address': '1 Main St, Chicago, IL 60601', 'owner_name': 'Owner One',
    }
    values.update(extra)
    return Lead(**values)


# --- Stage ---------------------------------------------------------------

def test_landline_with_an_unchecked_other_number_may_be_mobile():
    lead = _landline_lead(details=_numbers(
        {'phone': A, 'dnc': False, 'type': 'fixed line', 'lookup_status': 'verified'},
        {'phone': B, 'dnc': False},
    ))
    assert lead_service.unchecked_alternate_phones(lead) == [B]
    assert lead_service.derive_stage(lead) == 'maybe_mobile'


def test_landline_whose_other_numbers_are_all_checked_or_dnc_is_not_mobile():
    lead = _landline_lead(details=_numbers(
        {'phone': A, 'dnc': False, 'lookup_status': 'verified'},
        {'phone': B, 'dnc': False, 'type': 'voip', 'lookup_status': 'verified'},
        {'phone': C, 'dnc': True},
    ))
    assert lead_service.unchecked_alternate_phones(lead) == []
    assert lead_service.derive_stage(lead) == 'not_mobile'


def test_fixed_line_or_mobile_may_be_mobile():
    lead = _landline_lead(phone_line_type='fixed line or mobile')
    assert lead_service.derive_stage(lead) == 'maybe_mobile'


def test_maybe_mobile_can_join_a_campaign_but_not_mobile_cannot():
    maybe = _landline_lead(details=_numbers({'phone': A}, {'phone': B}))
    hopeless = _landline_lead()
    assert campaign_service.selection_reason(maybe) is None
    assert campaign_service.selection_reason(hopeless) is not None


# --- Sending -------------------------------------------------------------

@pytest.fixture
def live(make_user, session, monkeypatch):
    """Send one campaign in live mode against scripted Telnyx lookups."""
    owner = make_user(BROKER, role='broker')
    lookups = []
    outcomes = {}

    def lookup(phone):
        lookups.append(phone)
        line_type = outcomes[phone]
        return NumberLookupResult(phone_number=phone, status='verified',
                                  line_type=line_type, checked_at='2026-12-15T10:00:00Z')

    monkeypatch.setattr(campaign_service.number_lookup, 'lookup_number', lookup)
    monkeypatch.setattr(sms_service, 'send_sms',
                        lambda payload: {'data': {'id': f'sim-{payload["to"]}'}})
    monkeypatch.setattr(campaign_service, 'schedule_initial_followup', lambda *_: None)
    monkeypatch.setitem(campaign_service.settings['telnyx'], 'mode', 'telnyx')

    def run(lead: Lead, lines: dict[str, str]):
        outcomes.clear()
        outcomes.update(lines)
        campaign = Campaign(user_id=owner.id, name='Numbers', status='draft',
                            message_template='Hi {{first_name}}, about {{address}}.')
        session.add(campaign)
        session.flush()
        lead.user_id = owner.id
        lead.campaign_id = campaign.id
        session.add(lead)
        session.commit()
        lead_id = lead.id
        campaign_service.send(session, owner, campaign)
        from tests.conftest import drain_outbound_queue
        drain_outbound_queue()
        session.expire_all()
        job = session.query(OutboundSmsJob).filter(OutboundSmsJob.lead_id == lead_id).one()
        # Generated provider contact rows are discarded when the campaign ends.
        return job, session.get(Lead, lead_id)

    run.lookups = lookups
    return run


def test_a_landline_moves_on_to_the_next_number_until_one_is_mobile(live):
    lead = Lead(owner_name='Owner One', phone=A, property_address='1 Main St, Chicago, IL 60601',
                source='csv_import',
                details=_numbers({'phone': A}, {'phone': B}, {'phone': C}))
    job, lead = live(lead, {A: 'fixed line', B: 'voip', C: 'mobile'})

    assert live.lookups == [A, B, C]
    assert job.to_number == C
    assert job.status == 'accepted'
    assert lead.phone == C


def test_every_number_non_mobile_skips_the_lead_once_all_are_checked(live):
    lead = Lead(owner_name='Owner One', phone=A, property_address='1 Main St, Chicago, IL 60601',
                source='csv_import', details=_numbers({'phone': A}, {'phone': B}))
    job, lead = live(lead, {A: 'fixed line', B: 'fixed line'})

    assert live.lookups == [A, B]
    assert job.status == 'skipped'
    assert lead_service.derive_stage(lead) == 'not_mobile'


def test_a_maybe_mobile_lead_starts_on_its_unchecked_number(live):
    lead = _landline_lead(source='csv_import', details=_numbers(
        {'phone': A, 'type': 'fixed line', 'lookup_status': 'verified',
         'lookup_checked_at': '2026-12-01T10:00:00Z'},
        {'phone': B},
    ))
    job, lead = live(lead, {B: 'mobile'})

    # The known landline is not looked up (or paid for) again.
    assert live.lookups == [B]
    assert job.to_number == B
    assert job.status == 'accepted'


def test_fixed_line_or_mobile_known_before_the_campaign_is_sent(live):
    lead = _landline_lead(source='csv_import', phone_line_type='fixed line or mobile',
                          details=_numbers({'phone': A, 'type': 'fixed line or mobile',
                                            'lookup_status': 'verified',
                                            'lookup_checked_at': '2026-12-01T10:00:00Z'}))
    job, _lead = live(lead, {A: 'fixed line or mobile'})

    assert job.status == 'accepted'
    assert job.to_number == A


def test_fixed_line_or_mobile_found_during_the_send_is_still_skipped(live):
    lead = Lead(owner_name='Owner One', phone=A, property_address='1 Main St, Chicago, IL 60601',
                source='csv_import', details=_numbers({'phone': A}))
    job, lead = live(lead, {A: 'fixed line or mobile'})

    assert job.status == 'skipped'
    # Now it lands in "May not be mobile" for the broker to choose deliberately.
    assert lead_service.derive_stage(lead) == 'maybe_mobile'


def test_provider_contact_rows_never_fall_back(live):
    lead = Lead(owner_name='Owner One', phone=A, property_address='1 Main St, Chicago, IL 60601',
                source=campaign_service.PROVIDER_CONTACT_SOURCE,
                details=_numbers({'phone': A}, {'phone': B}))
    job, _lead = live(lead, {A: 'fixed line', B: 'mobile'})

    # Provider numbers each have their own row and job already.
    assert live.lookups == [A]
    assert job.status == 'skipped'
