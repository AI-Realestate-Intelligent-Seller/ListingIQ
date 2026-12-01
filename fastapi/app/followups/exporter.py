"""Full conversation exports for the Follow-ups workspace."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict

from openpyxl import Workbook
from sqlalchemy.orm import Session

from ..leads.service import lead_details, lead_phone_numbers, split_signals
from ..models import Booking, Conversation, Lead, Message


CONVERSATION_HEADERS = (
    'Category', 'Conversation ID', 'Owner Name', 'Phone', 'Primary Property Address',
    'Area', 'Campaign ID', 'Campaign Name', 'Lead Status', 'Queue Status',
    'Follow-up State', 'Reason', 'Handled By', 'AI Enabled', 'Awaiting Broker Reply',
    'Opted Out', 'Meeting Booked', 'Sent to Lofty', 'Reply Count', 'Message Count',
    'Latest Outbound Status', 'Latest Outbound Failure', 'Waiting Days',
    'First Reply At', 'Last Reply At', 'Latest Message', 'Latest Message At',
    'Created At', 'Follow-up Attempt Count', 'Follow-up Started At', 'Next Follow-up At',
    'Final Follow-up Sent At', 'Dead At', 'Processed At', 'Lead Context (JSON)',
    'Property Count', 'Lead and Property Details (JSON)',
    'Chat Transcript', 'Chat Messages (JSON)', 'Appointments (JSON)',
)

PROPERTY_HEADERS = (
    'Conversation ID', 'Lead ID', 'Owner Name', 'Primary Phone', 'Phone Numbers (JSON)',
    'Property Address', 'Area', 'Signals', 'Main Signal', 'Main Signal Basis',
    'Outreach Reason', 'Score', 'Source', 'DNC', 'Phone Line Type', 'Assigned Agent ID',
    'Assignment Stage', 'Latitude', 'Longitude', 'Geocoding Status',
    'Last Activity At', 'Refreshed At', 'Created At',
)

MESSAGE_HEADERS = (
    'Conversation ID', 'Message ID', 'Created At', 'Direction', 'Sender', 'From', 'To',
    'Text', 'Status', 'Event Type', 'Campaign ID', 'Property Key', 'Failure Code',
    'Failure Reason',
)

APPOINTMENT_HEADERS = (
    'Conversation ID', 'Booking ID', 'Title', 'Address', 'Start At', 'End At', 'Created At',
)


def _value(value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=_value, sort_keys=True)


def _property_record(lead: Lead) -> dict:
    return {
        'lead_id': lead.id,
        'owner_name': lead.owner_name,
        'phone': lead.phone,
        'phone_numbers': lead_phone_numbers(lead),
        'property_address': lead.property_address,
        'area': lead.area,
        'signals': split_signals(lead),
        'main_signal': lead.main_signal,
        'main_signal_basis': lead.main_signal_basis,
        'outreach_reason': lead.outreach_reason,
        'score': lead.score,
        'source': lead.source,
        'dnc': bool(lead.dnc),
        'phone_line_type': lead.phone_line_type,
        'assigned_agent_id': lead.assigned_agent_id,
        'assignment_stage': lead.assignment_stage,
        'latitude': lead.latitude,
        'longitude': lead.longitude,
        'geocoding_status': lead.geocoding_status,
        'last_activity_at': lead.last_activity_at,
        'refreshed_at': lead.refreshed_at,
        'created_at': lead.created_at,
        'details': lead_details(lead),
    }


def _message_record(message: Message) -> dict:
    sender = message.sender_user.full_name if message.sender_user else (
        'Owner' if message.direction == 'inbound' else 'AI/System'
    )
    return {
        'message_id': message.id,
        'created_at': message.created_at,
        'direction': message.direction,
        'sender': sender,
        'from': message.from_number,
        'to': message.to_number,
        'text': message.text,
        'status': message.status,
        'event_type': message.event_type,
        'campaign_id': message.campaign_id,
        'property_key': message.property_key,
        'failure_code': message.failure_code,
        'failure_reason': message.failure_reason,
    }


def _appointment_record(booking: Booking) -> dict:
    return {
        'booking_id': booking.id,
        'title': booking.title,
        'address': booking.location_address,
        'start_at': booking.start_at,
        'end_at': booking.end_at,
        'created_at': booking.created_at,
    }


def dataset(session: Session, rows: list[dict], category: str,
            brokerage_user_ids: list[int]) -> dict:
    conversation_ids = [row['id'] for row in rows]
    if not conversation_ids:
        return {'rows': rows, 'conversations': {}, 'properties': {}, 'messages': {},
                'appointments': {}}

    conversations = {item.id: item for item in (
        session.query(Conversation).filter(Conversation.id.in_(conversation_ids)).all()
    )}

    properties: dict[int, list[Lead]] = defaultdict(list)
    for lead in (session.query(Lead)
                 .filter(Lead.conversation_id.in_(conversation_ids))
                 .order_by(Lead.conversation_id, Lead.id).all()):
        properties[lead.conversation_id].append(lead)

    messages: dict[int, list[Message]] = defaultdict(list)
    for message in (session.query(Message)
                    .filter(Message.conversation_id.in_(conversation_ids))
                    .order_by(Message.conversation_id, Message.created_at, Message.id).all()):
        messages[message.conversation_id].append(message)

    appointments: dict[int, list[Booking]] = defaultdict(list)
    ids_by_contact = defaultdict(list)
    for row in rows:
        ids_by_contact[row['contact']].append(row['id'])
    for booking in (session.query(Booking)
                    .filter(Booking.user_id.in_(brokerage_user_ids),
                            Booking.phone.in_(list(ids_by_contact))).order_by(Booking.start_at).all()):
        for conversation_id in ids_by_contact[booking.phone]:
            appointments[conversation_id].append(booking)

    return {
        'rows': rows,
        'category': category,
        'conversations': conversations,
        'properties': properties,
        'messages': messages,
        'appointments': appointments,
    }


def _conversation_row(data: dict, row: dict) -> list:
    conversation_id = row['id']
    conversation = data['conversations'].get(conversation_id)
    property_records = [_property_record(item) for item in data['properties'].get(conversation_id, [])]
    message_records = [_message_record(item) for item in data['messages'].get(conversation_id, [])]
    appointment_records = [_appointment_record(item) for item in data['appointments'].get(conversation_id, [])]
    transcript = '\n'.join(
        f"{_value(item['created_at'])} | {item['sender']} | {item['text'] or ''}"
        for item in message_records
    )
    opted_out = row['lead_status'] == 'dnc' or row['dnc_alert'] or row['reason'] == 'opted_out'
    return [
        data['category'], conversation_id, row['name'], row['contact'], row['property_address'],
        row['area'], row['campaign_id'], row['campaign_name'], row['lead_status'],
        row['queue_status'], row['followup_state'], row['reason_label'], row['handled_by'],
        row['ai_enabled'], row['awaiting_broker_reply'], opted_out, row['meeting_booked'],
        row['sent_to_lofty'], row['reply_count'], row['message_count'],
        row['latest_outbound_status'], row['latest_outbound_failure_reason'], row['waiting_days'],
        row['first_reply_at'], row['last_reply_at'], row['latest_message'],
        row['latest_message_at'], row['created_at'],
        conversation.followup_attempt_count if conversation else None,
        conversation.followup_started_at if conversation else None,
        conversation.next_followup_at if conversation else None,
        conversation.final_followup_sent_at if conversation else None,
        conversation.dead_at if conversation else None,
        conversation.processed_at if conversation else None,
        conversation.lead_context if conversation else None,
        len(property_records),
        _json(property_records), transcript, _json(message_records), _json(appointment_records),
    ]


def csv_bytes(data: dict) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(CONVERSATION_HEADERS)
    for row in data['rows']:
        writer.writerow([_value(value) for value in _conversation_row(data, row)])
    return output.getvalue().encode('utf-8-sig')


def xlsx_bytes(data: dict) -> bytes:
    workbook = Workbook(write_only=True)

    conversations = workbook.create_sheet('Conversations')
    conversations.append(CONVERSATION_HEADERS[:-4])
    for row in data['rows']:
        conversations.append([_value(value) for value in _conversation_row(data, row)[:-4]])

    properties_sheet = workbook.create_sheet('Properties')
    properties_sheet.append(PROPERTY_HEADERS)
    details_sheet = workbook.create_sheet('Property Details')
    details_sheet.append(('Conversation ID', 'Lead ID', 'Field', 'Value'))
    for row in data['rows']:
        for lead in data['properties'].get(row['id'], []):
            record = _property_record(lead)
            properties_sheet.append([
                row['id'], lead.id, lead.owner_name, lead.phone, _json(record['phone_numbers']),
                lead.property_address, lead.area, ', '.join(record['signals']), lead.main_signal,
                lead.main_signal_basis, lead.outreach_reason, lead.score, lead.source, bool(lead.dnc),
                lead.phone_line_type, lead.assigned_agent_id, lead.assignment_stage, lead.latitude,
                lead.longitude, lead.geocoding_status, _value(lead.last_activity_at),
                _value(lead.refreshed_at), _value(lead.created_at),
            ])
            for field, value in record['details'].items():
                details_sheet.append((row['id'], lead.id, field, _json(value)))

    messages_sheet = workbook.create_sheet('Messages')
    messages_sheet.append(MESSAGE_HEADERS)
    for row in data['rows']:
        for message in data['messages'].get(row['id'], []):
            record = _message_record(message)
            messages_sheet.append([row['id'], *[_value(record[key]) for key in (
                'message_id', 'created_at', 'direction', 'sender', 'from', 'to', 'text', 'status',
                'event_type', 'campaign_id', 'property_key', 'failure_code', 'failure_reason',
            )]])

    appointments_sheet = workbook.create_sheet('Appointments')
    appointments_sheet.append(APPOINTMENT_HEADERS)
    for row in data['rows']:
        for booking in data['appointments'].get(row['id'], []):
            record = _appointment_record(booking)
            appointments_sheet.append([row['id'], *[_value(record[key]) for key in (
                'booking_id', 'title', 'address', 'start_at', 'end_at', 'created_at',
            )]])

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
