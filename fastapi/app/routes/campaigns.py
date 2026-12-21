"""Campaigns API — drafting, sending and reporting on batches of outreach.

Every campaign belongs to the authenticated broker (Campaign.user_id), taken
from the JWT and never from the request, so one brokerage can never read, edit
or send another's. The lead pool decides *who* is contacted; this module owns
*what they are sent* and *how it went*.
"""

from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..leads import campaign as campaign_service
from ..leads import timing_analysis
from ..logger import get_logger
from ..models import Campaign, Experiment, User
from ..reports import exporter as report_exporter
from .. import cache, query_progress
from ..schemas import (
    CampaignDetail,
    CampaignAudienceDistribution,
    CampaignDraftRequest,
    CampaignDraftResult,
    CampaignOut,
    CampaignPreview,
    CampaignMainSignalRequest,
    CampaignReasonSuggestionRequest,
    CampaignReasonSuggestions,
    CampaignRemoveRecipientsRequest,
    CampaignRandomDraftRequest,
    CampaignUpdateRequest,
)
from .auth import get_current_user, get_db

router = APIRouter()
logger = get_logger(__name__)

# The same roles that may work a lead pool may run its campaigns.
CAMPAIGN_ROLES = {'hob', 'broker', 'agent'}


def _require_access(user: User) -> None:
    if user.role not in CAMPAIGN_ROLES:
        raise HTTPException(status_code=403, detail='Your role does not have access to campaigns.')


def _load(session: Session, user: User, campaign_id: int):
    try:
        return campaign_service.owned(session, user, campaign_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))


@router.get('', response_model=list[CampaignOut])
def list_campaigns(current_user: User = Depends(get_current_user),
                   session: Session = Depends(get_db)):
    """Every campaign with its delivered / replied / no-reply counts."""
    _require_access(current_user)
    return _cached_overview(session, current_user)


def _campaigns_cache_key(user: User):
    """Cache namespace, dependencies and key — shared by the list and its /load shortcut."""
    return ('campaigns', cache.DASHBOARD_TABLES, {'user': user.id, 'role': user.role})


def _cached_overview(session: Session, user: User, progress=None) -> list[dict]:
    """Campaign list with counts, served from Redis when fresh."""
    return cache.get_or_load(
        *_campaigns_cache_key(user),
        lambda: campaign_service.overview(session, user, progress=progress),
    )


def _load_campaigns_job(job_id: str, user_id: int) -> None:
    session = SessionLocal()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise LookupError('The account no longer exists.')
        rows = _cached_overview(
            session,
            user,
            progress=lambda total, loaded: query_progress.update(
                job_id, total=total, loaded=loaded,
            ),
        )
        query_progress.complete(job_id, rows, total=len(rows))
    except Exception as error:  # noqa: BLE001 - the job must report every failure
        query_progress.fail(job_id, error)
    finally:
        session.close()


@router.get('/analysis/audiences', response_model=list[CampaignAudienceDistribution])
def campaign_audience_analysis(current_user: User = Depends(get_current_user),
                               session: Session = Depends(get_db)):
    """Recipient distributions for comparing campaign experiment runs."""
    _require_access(current_user)
    return cache.get_or_load(
        'campaign-audience-analysis-v1',
        cache.DASHBOARD_TABLES,
        {'user': current_user.id, 'role': current_user.role},
        lambda: campaign_service.audience_distributions(session, current_user),
    )


@router.get('/analysis/timing')
def campaign_timing_analysis(
    tz: str = Query('UTC', max_length=64),
    date_from: date | None = None,
    date_to: date | None = None,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Outreach volume and reply performance by send weekday and week of month."""
    _require_access(current_user)
    zone = timing_analysis.resolve_timezone(tz).key
    return cache.get_or_load(
        'campaign-timing-analysis-v2',
        cache.DASHBOARD_TABLES,
        {'user': current_user.id, 'role': current_user.role, 'tz': zone,
         'from': date_from.isoformat() if date_from else None,
         'to': date_to.isoformat() if date_to else None},
        lambda: timing_analysis.timing_patterns(session, current_user, zone, date_from, date_to),
    )


@router.get('/analysis/report')
def campaign_analysis_report(
    format: str = Query('xlsx', pattern='^(csv|xlsx)$'),
    date_from: date | None = None,
    date_to: date | None = None,
    outcome: str = Query('all', pattern='^(all|positive|replied|no_reply)$'),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Download the role-scoped Campaign Analytics view with its active filters."""
    _require_access(current_user)
    rows = [dict(row) for row in _cached_overview(session, current_user)]
    rows = [row for row in rows if (row.get('delivered') or 0) > 0]

    def included(row: dict) -> bool:
        sent_at = row.get('sent_at')
        if isinstance(sent_at, str):
            try:
                sent_at = datetime.fromisoformat(sent_at.replace('Z', '+00:00'))
            except ValueError:
                sent_at = None
        sent_date = sent_at.date() if sent_at else None
        if date_from and (sent_date is None or sent_date < date_from):
            return False
        if date_to and (sent_date is None or sent_date > date_to):
            return False
        if outcome == 'positive' and not row.get('positive_replies'):
            return False
        if outcome == 'replied' and not row.get('replied'):
            return False
        if outcome == 'no_reply' and row.get('replied'):
            return False
        return True

    rows = [row for row in rows if included(row)]
    campaign_ids = [row['id'] for row in rows]
    campaign_models = {
        item.id: item for item in session.query(Campaign).filter(Campaign.id.in_(campaign_ids)).all()
    } if campaign_ids else {}
    experiment_ids = {item.experiment_id for item in campaign_models.values() if item.experiment_id}
    experiments = {
        item.id: item for item in session.query(Experiment).filter(Experiment.id.in_(experiment_ids)).all()
    } if experiment_ids else {}
    for row in rows:
        campaign = campaign_models.get(row['id'])
        experiment = experiments.get(campaign.experiment_id) if campaign else None
        row.update(
            experiment_id=experiment.id if experiment else None,
            experiment_name=experiment.name if experiment else '',
            experiment_variant=campaign.experiment_variant if campaign else '',
            goal_notes=experiment.goal_notes if experiment else '',
        )

    filters = {
        'date_from': date_from,
        'date_to': date_to,
        'outcome_label': {
            'all': 'All results', 'positive': 'Has positive replies',
            'replied': 'Has any replies', 'no_reply': 'Outreached, no replies',
        }[outcome],
    }
    content = (report_exporter.campaign_csv(rows, filters) if format == 'csv'
               else report_exporter.campaign_xlsx(rows, filters))
    media_type = ('text/csv; charset=utf-8' if format == 'csv'
                  else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    return Response(
        content=content,
        media_type=media_type,
        headers={'Content-Disposition': f'attachment; filename="campaign-analytics-report.{format}"'},
    )


@router.get('/report')
def campaigns_report(
    format: str = Query('xlsx', pattern='^(csv|xlsx)$'),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Download every role-scoped campaign displayed in the Campaigns tab."""
    _require_access(current_user)
    rows = [dict(row) for row in _cached_overview(session, current_user)]
    campaign_ids = [row['id'] for row in rows]
    campaign_models = {
        item.id: item for item in session.query(Campaign).filter(Campaign.id.in_(campaign_ids)).all()
    } if campaign_ids else {}
    experiment_ids = {item.experiment_id for item in campaign_models.values() if item.experiment_id}
    experiments = {
        item.id: item for item in session.query(Experiment).filter(Experiment.id.in_(experiment_ids)).all()
    } if experiment_ids else {}
    for row in rows:
        campaign = campaign_models.get(row['id'])
        experiment = experiments.get(campaign.experiment_id) if campaign else None
        row.update(
            experiment_id=experiment.id if experiment else None,
            experiment_name=experiment.name if experiment else '',
            experiment_variant=campaign.experiment_variant if campaign else '',
            goal_notes=experiment.goal_notes if experiment else '',
        )
    content = (report_exporter.campaigns_csv(rows) if format == 'csv'
               else report_exporter.campaigns_xlsx(rows))
    media_type = ('text/csv; charset=utf-8' if format == 'csv'
                  else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    return Response(content=content, media_type=media_type, headers={
        'Content-Disposition': f'attachment; filename="campaigns-report.{format}"',
    })


def _create_draft_job(job_id: str, user_id: int, payload: dict) -> None:
    """Build one complete draft off-request using the existing progress worker."""
    session = SessionLocal()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise LookupError('The account no longer exists.')
        _require_access(user)
        campaign, not_added = campaign_service.create_draft(
            session,
            user,
            payload['lead_ids'],
            payload.get('name') or '',
            payload.get('message_template') or '',
            group_mode=True,
            progress=lambda total, loaded: query_progress.update(
                job_id, total=total, loaded=loaded,
            ),
        )
        result = {
            'campaign': campaign_service.detail(
                session, user, campaign, preview_page=1,
            ),
            'not_added': not_added,
        }
        query_progress.complete(
            job_id, result, total=len(set(payload['lead_ids'])),
        )
        logger.info(
            'Campaign draft %s for user %s: %s locked recipients',
            campaign.id, user_id, campaign_service.member_count(session, user, campaign),
        )
    except Exception as error:  # noqa: BLE001 - every job failure must be visible
        session.rollback()
        query_progress.fail(job_id, error)
    finally:
        session.close()


@router.post('/load', status_code=202)
def start_campaign_load(
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Start a counted campaign query whose progress is held in Redis."""
    _require_access(current_user)
    # Already cached and current: answer now, no job for the browser to poll.
    cached = cache.peek(*_campaigns_cache_key(current_user))
    if cached is not None:
        return {'job_id': None, 'status': 'completed', 'result': cached}
    try:
        job = query_progress.create(current_user.id, 'campaigns')
    except query_progress.ProgressStoreUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error))
    background.add_task(_load_campaigns_job, job['job_id'], current_user.id)
    return {'job_id': job['job_id']}


@router.post('/draft', response_model=CampaignDraftResult)
def create_draft(payload: CampaignDraftRequest,
                 current_user: User = Depends(get_current_user),
                 session: Session = Depends(get_db)):
    """Hold the selected leads under a new draft, ready to compose. Sends nothing."""
    _require_access(current_user)
    try:
        campaign, not_added = campaign_service.create_draft(
            session, current_user, payload.lead_ids,
            payload.name or '', payload.message_template or '', group_mode=True)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    logger.info('Campaign draft %s for user %s: %s leads',
                campaign.id, current_user.id,
                campaign_service.member_count(session, current_user, campaign))
    return {'campaign': campaign_service.detail(session, current_user, campaign, preview_page=1),
            'not_added': not_added}


@router.post('/draft/random', response_model=CampaignDraftResult)
def create_random_draft(payload: CampaignRandomDraftRequest,
                        current_user: User = Depends(get_current_user),
                        session: Session = Depends(get_db)):
    """Open the campaign editor with a random sample from the current Lead Pool."""
    _require_access(current_user)
    try:
        campaign, not_added = campaign_service.create_random_draft(
            session, current_user, payload.count,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        'campaign': campaign_service.detail(session, current_user, campaign, preview_page=1),
        'not_added': not_added,
    }


@router.post('/draft/load', status_code=202)
def start_draft_creation(
    payload: CampaignDraftRequest,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Queue full-selection validation; preview pagination is not job input."""
    _require_access(current_user)
    try:
        job = query_progress.create(current_user.id, 'campaign-draft')
    except query_progress.ProgressStoreUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error))
    background.add_task(_create_draft_job, job['job_id'], current_user.id, {
        'lead_ids': payload.lead_ids,
        'name': payload.name,
        'message_template': payload.message_template,
    })
    return {'job_id': job['job_id']}


@router.post('/draft/random/load', status_code=202)
def start_random_draft_creation(
    payload: CampaignRandomDraftRequest,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Queue a random Lead Pool sample through the normal large-draft worker."""
    _require_access(current_user)
    try:
        lead_ids = campaign_service.random_draft_lead_ids(
            session, current_user, payload.count,
        )
        job = query_progress.create(current_user.id, 'campaign-draft')
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except query_progress.ProgressStoreUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error))
    background.add_task(_create_draft_job, job['job_id'], current_user.id, {
        'lead_ids': lead_ids,
        'name': '',
        'message_template': '',
    })
    return {'job_id': job['job_id']}


@router.get('/{campaign_id}', response_model=CampaignDetail)
def campaign_detail(campaign_id: int,
                    preview_page: int = Query(1, ge=1),
                    signal: list[str] = Query(default=[]),
                    no_signal: bool = False,
                    client_type: str | None = None,
                    main_signal: str | None = None,
                    area: str | None = None,
                    search: str | None = None,
                    current_user: User = Depends(get_current_user),
                    session: Session = Depends(get_db)):
    """One campaign with the requested 20-recipient preview page."""
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        return campaign_service.detail(
            session, current_user, campaign, preview_page=preview_page,
            filters={'signals': signal, 'no_signal': no_signal,
                     'client_type': client_type, 'main_signal': main_signal,
                     'area': area, 'search': search},
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.patch('/{campaign_id}', response_model=CampaignDetail)
def update_campaign(campaign_id: int, payload: CampaignUpdateRequest,
                    preview_page: int = Query(1, ge=1),
                    current_user: User = Depends(get_current_user),
                    session: Session = Depends(get_db)):
    """Rename the campaign or rewrite its message. Only a draft may be rewritten."""
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        campaign_service.update_draft(session, current_user, campaign, payload.name,
                                      payload.message_template, payload.outreach_reason,
                                      payload.reason_group.dict() if payload.reason_group else None)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return campaign_service.detail(
        session, current_user, campaign, preview_page=preview_page,
    )


@router.post('/{campaign_id}/reason-suggestions', response_model=CampaignReasonSuggestions)
def suggest_reasons(campaign_id: int, payload: CampaignReasonSuggestionRequest | None = None,
                    current_user: User = Depends(get_current_user),
                    session: Session = Depends(get_db)):
    """Reason wordings that fit the signals this set of leads has in common.

    POST rather than GET: each call spends an AI provider request, so it should not
    be something a browser or a proxy can repeat on its own.
    """
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        return campaign_service.suggest_reasons(
            session, current_user, campaign, signal=payload.signal if payload else None,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get('/{campaign_id}/preview', response_model=CampaignPreview)
def preview_campaign(campaign_id: int,
                     preview_page: int = Query(1, ge=1),
                     signal: list[str] = Query(default=[]),
                     no_signal: bool = False,
                     client_type: str | None = None,
                     main_signal: str | None = None,
                     area: str | None = None,
                     search: str | None = None,
                     current_user: User = Depends(get_current_user),
                     session: Session = Depends(get_db)):
    """What each recipient would read, without sending anything."""
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        return campaign_service.preview(
            session, current_user, campaign, page=preview_page,
            filters={'signals': signal, 'no_signal': no_signal,
                     'client_type': client_type, 'main_signal': main_signal,
                     'area': area, 'search': search},
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post('/{campaign_id}/recipients/main-signal')
def assign_main_signal(campaign_id: int, payload: CampaignMainSignalRequest,
                       preview_page: int = Query(1, ge=1),
                       signal: list[str] = Query(default=[]),
                       no_signal: bool = False,
                       client_type: str | None = None,
                       main_signal: str | None = None,
                       area: str | None = None,
                       search: str | None = None,
                       current_user: User = Depends(get_current_user),
                       session: Session = Depends(get_db)):
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        result = campaign_service.assign_main_signal(
            session, current_user, campaign, payload.main_signal,
            payload.selection.dict(),
        )
    except ValueError as error:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    return {'result': result, 'campaign': campaign_service.detail(
        session, current_user, campaign, preview_page=preview_page,
        filters={'signals': signal, 'no_signal': no_signal,
                 'client_type': client_type, 'main_signal': main_signal,
                 'area': area, 'search': search},
    )}


@router.post('/{campaign_id}/recipients/remove')
def remove_recipients(campaign_id: int, payload: CampaignRemoveRecipientsRequest,
                      preview_page: int = Query(1, ge=1),
                      signal: list[str] = Query(default=[]),
                      no_signal: bool = False,
                      client_type: str | None = None,
                      main_signal: str | None = None,
                      area: str | None = None,
                      search: str | None = None,
                      current_user: User = Depends(get_current_user),
                      session: Session = Depends(get_db)):
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        result = campaign_service.remove_recipients(
            session, current_user, campaign, payload.selection.dict(),
        )
    except ValueError as error:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    return {'result': result, 'campaign': campaign_service.detail(
        session, current_user, campaign, preview_page=preview_page,
        filters={'signals': signal, 'no_signal': no_signal,
                 'client_type': client_type, 'main_signal': main_signal,
                 'area': area, 'search': search},
    )}


@router.post('/{campaign_id}/send')
def send_campaign(campaign_id: int, current_user: User = Depends(get_current_user),
                  session: Session = Depends(get_db)):
    """Validate and durably enqueue the complete draft, then return immediately."""
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    try:
        result = campaign_service.send(session, current_user, campaign)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    logger.info('Campaign %s queued by user %s: %s queued, %s skipped',
                campaign.id, current_user.id, result['queued'], len(result['skipped']))
    return result


@router.delete('/{campaign_id}')
def delete_campaign(campaign_id: int, current_user: User = Depends(get_current_user),
                    session: Session = Depends(get_db)):
    """Discard a draft. A sent campaign is a record and cannot be deleted."""
    _require_access(current_user)
    campaign = _load(session, current_user, campaign_id)
    if campaign.status != 'draft':
        raise HTTPException(status_code=400,
                            detail='A campaign that has been sent cannot be deleted.')
    # Real leads return to the pool; generated provider-contact rows disappear.
    campaign_service.release_draft_members(session, current_user, campaign)
    session.delete(campaign)
    session.commit()
    return {'deleted': campaign_id}
