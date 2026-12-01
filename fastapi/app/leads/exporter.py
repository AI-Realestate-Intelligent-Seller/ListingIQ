"""CSV and XLSX downloads for leads that need offline correction."""

from __future__ import annotations

import csv
import io
from typing import Iterable

from openpyxl import Workbook


HEADERS = (
    'Lead ID', 'Owner Name', 'Phone', 'Phone 2', 'Phone 3', 'Phone Line Types',
    'Property Address', 'Area', 'Signals', 'Outreach Reason', 'Property Type',
    'Estimated Value', 'Listing Price', 'Source', 'Score', 'Stage', 'Last Activity',
    'Created At',
)


def _value(value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def rows(leads: Iterable[dict]) -> list[list]:
    exported = []
    for lead in leads:
        phones = lead.get('phone_numbers') or []
        supplemental = [item.get('phone', '') for item in phones
                        if item.get('phone') and item.get('phone') != lead.get('phone')]
        line_types = ([lead.get('phone_line_type')] if lead.get('phone_line_type') else [])
        line_types.extend(item.get('type', '') for item in phones if item.get('type'))
        exported.append([
            lead.get('id'),
            lead.get('owner_name'),
            lead.get('phone'),
            supplemental[0] if supplemental else '',
            supplemental[1] if len(supplemental) > 1 else '',
            ', '.join(dict.fromkeys(line_types)),
            lead.get('property_address'),
            lead.get('area'),
            ', '.join(item.get('label', '') for item in lead.get('signals') or []),
            lead.get('outreach_reason'),
            lead.get('property_type'),
            lead.get('estimated_value'),
            lead.get('listing_price'),
            lead.get('source'),
            lead.get('score'),
            lead.get('stage'),
            lead.get('last_activity_at'),
            lead.get('created_at'),
        ])
    return [[_value(value) for value in row] for row in exported]


def csv_bytes(leads: Iterable[dict]) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(HEADERS)
    writer.writerows(rows(leads))
    # A BOM lets Excel recognize UTF-8 owner names without an import wizard.
    return output.getvalue().encode('utf-8-sig')


def xlsx_bytes(leads: Iterable[dict]) -> bytes:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet('Leads')
    sheet.append(HEADERS)
    for row in rows(leads):
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
