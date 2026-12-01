"""Focused checks for downloadable analytics and overview reports."""

import csv
import io
from datetime import datetime

from openpyxl import load_workbook

from app.models import Campaign, Conversation, Experiment, Lead, Message
from app.reports import exporter


def test_campaign_analytics_report_is_filtered_and_contains_experiment_context(
        session, make_user, client, auth_header):
    owner = make_user('report-owner@example.com', role='broker')
    experiment = Experiment(
        user_id=owner.id, name='Opening test', goal_notes='Increase positive replies',
        test_dimension='tone', winner_metric='reply_rate', allocation_mode='balanced',
        timezone='UTC', scheduled_at=datetime(2026, 11, 10), status='running',
        variant_config='[]', campaign_ids='[]', total_leads=1,
    )
    session.add(experiment)
    session.flush()
    campaign = Campaign(
        user_id=owner.id, experiment_id=experiment.id, experiment_variant='Variant A',
        name='Opening test · Variant A', message_template='Hi {{first_name}}',
        status='sent', sent_at=datetime(2026, 11, 12),
    )
    session.add(campaign)
    session.flush()
    session.add(Campaign(
        user_id=owner.id, name='Future draft', message_template='Draft message', status='draft',
    ))
    conversation = Conversation(user_id=owner.id, contact='+13125550101', lead_status='interested')
    session.add(conversation)
    session.flush()
    session.add(Lead(user_id=owner.id, campaign_id=campaign.id, conversation_id=conversation.id,
                     owner_name='Alex', phone='+13125550101', property_address='1 Main St'))
    session.add_all([
        Message(conversation_id=conversation.id, campaign_id=campaign.id, direction='outbound',
                event_type='outreach.initial', status='sent', text='Hi Alex'),
        Message(conversation_id=conversation.id, direction='inbound', status='received', text='Interested'),
    ])
    session.commit()
    response = client.get(
        '/api/v1/campaigns/analysis/report?format=csv&date_from=2026-11-01&date_to=2026-11-30&outcome=positive',
        headers=auth_header(owner.email),
    )

    assert response.status_code == 200, response.text
    assert 'campaign-analytics-report.csv' in response.headers['content-disposition']
    rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
    assert ['Report', 'Campaign Analytics'] in rows
    header_index = rows.index(list(exporter.CAMPAIGN_HEADERS))
    record = dict(zip(rows[header_index], rows[header_index + 1]))
    assert record['Campaign'] == 'Opening test · Variant A'
    assert record['Experiment'] == 'Opening test'
    assert record['Goal / Notes'] == 'Increase positive replies'
    assert record['Positive Reply Rate'] == '100.0'

    campaigns_response = client.get(
        '/api/v1/campaigns/report?format=xlsx', headers=auth_header(owner.email),
    )
    assert campaigns_response.status_code == 200, campaigns_response.text
    assert 'campaigns-report.xlsx' in campaigns_response.headers['content-disposition']
    workbook = load_workbook(io.BytesIO(campaigns_response.content), read_only=True)
    assert workbook.sheetnames == ['Summary', 'Launched', 'Drafts']
    launched_rows = list(workbook['Launched'].iter_rows(values_only=True))
    draft_rows = list(workbook['Drafts'].iter_rows(values_only=True))
    assert any(row[1] == 'Opening test · Variant A' for row in launched_rows[1:])
    assert any(row[1] == 'Future draft' for row in draft_rows[1:])


def test_overview_xlsx_flattens_metrics_and_team_workload():
    content = exporter.overview_xlsx('hob', {
        'total_campaigns': 4,
        'other_lead_breakdown': {'confirmed_non_mobile': 2},
        'workload': [{'user_id': 9, 'name': 'Agent One', 'role': 'agent', 'lead_count': 3}],
    })
    workbook = load_workbook(io.BytesIO(content), read_only=True)
    assert workbook.sheetnames == ['Overview', 'Team Workload']
    assert ('Total Campaigns', 4) in list(workbook['Overview'].iter_rows(values_only=True))
    assert (9, 'Agent One', 'agent', 3) in list(workbook['Team Workload'].iter_rows(values_only=True))
