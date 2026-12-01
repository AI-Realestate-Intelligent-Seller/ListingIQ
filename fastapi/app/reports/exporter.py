"""CSV and XLSX renderers for campaign analytics and dashboard overview reports."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping

from openpyxl import Workbook


CAMPAIGN_HEADERS = (
    'Campaign ID', 'Campaign', 'Experiment ID', 'Experiment', 'Variant',
    'Goal / Notes', 'Owner', 'Owner Email', 'Status', 'Sent At', 'Created At',
    'Recipients', 'Outreached', 'Replied', 'Not Replied', 'Positive Replies',
    'Not Sent', 'Delivery Rate', 'Reply Rate', 'Positive Reply Rate',
    'Outreach Reason', 'Message Template',
)


def _value(value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    return value


def _rate(numerator: int, denominator: int):
    return round(numerator / denominator * 100, 1) if denominator else ''


def campaign_rows(campaigns: Iterable[Mapping]) -> list[list]:
    rows = []
    for campaign in campaigns:
        recipients = campaign.get('recipients', 0) or 0
        delivered = min(campaign.get('delivered', 0) or 0, recipients)
        replied = min(campaign.get('replied', 0) or 0, delivered)
        positive = min(campaign.get('positive_replies', 0) or 0, replied)
        rows.append([
            campaign.get('id'), campaign.get('name'), campaign.get('experiment_id'),
            campaign.get('experiment_name'), campaign.get('experiment_variant'),
            campaign.get('goal_notes'), campaign.get('broker_name'),
            campaign.get('broker_email'), campaign.get('status'), campaign.get('sent_at'),
            campaign.get('created_at'), recipients, delivered, replied,
            max(delivered - replied, 0), positive,
            campaign.get('not_sent', max(recipients - delivered, 0)),
            _rate(delivered, recipients), _rate(replied, delivered),
            _rate(positive, delivered), campaign.get('outreach_reason'),
            campaign.get('message_template'),
        ])
    return [[_value(value) for value in row] for row in rows]


def _campaign_summary(campaigns: list[Mapping], filters: Mapping) -> list[tuple]:
    rows = campaign_rows(campaigns)
    recipients = sum(int(row[11] or 0) for row in rows)
    delivered = sum(int(row[12] or 0) for row in rows)
    replied = sum(int(row[13] or 0) for row in rows)
    positive = sum(int(row[15] or 0) for row in rows)
    return [
        ('Report', 'Campaign Analytics'),
        ('From', filters.get('date_from') or 'All time'),
        ('To', filters.get('date_to') or 'All time'),
        ('Reply result', filters.get('outcome_label') or 'All results'),
        ('Campaigns', len(campaigns)),
        ('Recipients', recipients),
        ('Outreached', delivered),
        ('Replied', replied),
        ('Positive replies', positive),
        ('Reply rate', f'{_rate(replied, delivered)}%' if delivered else ''),
        ('Positive reply rate', f'{_rate(positive, delivered)}%' if delivered else ''),
    ]


def campaign_csv(campaigns: list[Mapping], filters: Mapping) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerows(_campaign_summary(campaigns, filters))
    writer.writerow(())
    writer.writerow(CAMPAIGN_HEADERS)
    writer.writerows(campaign_rows(campaigns))
    return output.getvalue().encode('utf-8-sig')


def campaign_xlsx(campaigns: list[Mapping], filters: Mapping) -> bytes:
    workbook = Workbook(write_only=True)
    summary = workbook.create_sheet('Summary')
    summary.append(('Metric', 'Value'))
    for row in _campaign_summary(campaigns, filters):
        summary.append(row)
    details = workbook.create_sheet('Campaigns')
    details.append(CAMPAIGN_HEADERS)
    for row in campaign_rows(campaigns):
        details.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _campaigns_tab_summary(campaigns: list[Mapping]) -> list[tuple]:
    launched = [row for row in campaigns if row.get('status') != 'draft']
    drafts = [row for row in campaigns if row.get('status') == 'draft']
    rows = campaign_rows(launched)
    delivered = sum(int(row[12] or 0) for row in rows)
    replied = sum(int(row[13] or 0) for row in rows)
    positive = sum(int(row[15] or 0) for row in rows)
    return [
        ('Report', 'Campaigns'),
        ('Total campaigns', len(campaigns)),
        ('Launched campaigns', len(launched)),
        ('Draft campaigns', len(drafts)),
        ('Total recipients', sum(int(row.get('recipients', 0) or 0) for row in campaigns)),
        ('Outreached', delivered),
        ('Replied', replied),
        ('Positive replies', positive),
        ('Reply rate', f'{_rate(replied, delivered)}%' if delivered else ''),
        ('Positive reply rate', f'{_rate(positive, delivered)}%' if delivered else ''),
    ]


def campaigns_csv(campaigns: list[Mapping]) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerows(_campaigns_tab_summary(campaigns))
    writer.writerow(())
    writer.writerow(CAMPAIGN_HEADERS)
    writer.writerows(campaign_rows(campaigns))
    return output.getvalue().encode('utf-8-sig')


def campaigns_xlsx(campaigns: list[Mapping]) -> bytes:
    workbook = Workbook(write_only=True)
    summary = workbook.create_sheet('Summary')
    summary.append(('Metric', 'Value'))
    for row in _campaigns_tab_summary(campaigns):
        summary.append(row)
    for title, selected in (
        ('Launched', [row for row in campaigns if row.get('status') != 'draft']),
        ('Drafts', [row for row in campaigns if row.get('status') == 'draft']),
    ):
        sheet = workbook.create_sheet(title)
        sheet.append(CAMPAIGN_HEADERS)
        for row in campaign_rows(selected):
            sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _flatten_metrics(metrics: Mapping, prefix: str = '') -> list[tuple[str, object]]:
    rows = []
    for key, value in metrics.items():
        label = f'{prefix} {key}'.strip().replace('_', ' ').title()
        if isinstance(value, Mapping):
            rows.extend(_flatten_metrics(value, label))
        elif isinstance(value, list):
            continue
        else:
            rows.append((label, _value(value)))
    return rows


def _workload_rows(metrics: Mapping) -> list[tuple]:
    return [
        (item.get('user_id'), item.get('name'), item.get('role'), item.get('lead_count'))
        for item in metrics.get('workload', [])
    ]


def _event_rows(metrics: Mapping) -> list[tuple]:
    return [
        (item.get('id'), item.get('name'), item.get('title'), item.get('start_at'), item.get('end_at'))
        for item in metrics.get('upcoming_events', [])
    ]


def overview_csv(role: str, metrics: Mapping) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(('Overview Report', role.upper()))
    writer.writerow(())
    writer.writerow(('Metric', 'Value'))
    writer.writerows(_flatten_metrics(metrics))
    workload = _workload_rows(metrics)
    if workload:
        writer.writerow(())
        writer.writerow(('Team Member ID', 'Team Member', 'Role', 'Lead Count'))
        writer.writerows(workload)
    events = _event_rows(metrics)
    if events:
        writer.writerow(())
        writer.writerow(('Event ID', 'Contact', 'Title', 'Starts At', 'Ends At'))
        writer.writerows(events)
    return output.getvalue().encode('utf-8-sig')


def overview_xlsx(role: str, metrics: Mapping) -> bytes:
    workbook = Workbook(write_only=True)
    summary = workbook.create_sheet('Overview')
    summary.append(('Overview Report', role.upper()))
    summary.append(('Metric', 'Value'))
    for row in _flatten_metrics(metrics):
        summary.append(row)
    workload = _workload_rows(metrics)
    if workload:
        team = workbook.create_sheet('Team Workload')
        team.append(('Team Member ID', 'Team Member', 'Role', 'Lead Count'))
        for row in workload:
            team.append(row)
    events = _event_rows(metrics)
    if events:
        event_sheet = workbook.create_sheet('Upcoming Events')
        event_sheet.append(('Event ID', 'Contact', 'Title', 'Starts At', 'Ends At'))
        for row in events:
            event_sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
