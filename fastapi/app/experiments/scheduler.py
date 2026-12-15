"""Small persisted scheduler for due experiment campaign variants."""

import threading
from datetime import datetime, timedelta

from sqlalchemy import or_

from ..db import SessionLocal
from ..leads import campaign as campaign_service
from ..logger import get_logger
from ..models import Campaign, Experiment, User

logger = get_logger(__name__)
_stop = threading.Event()
_worker = None


# A launch only validates and enqueues jobs, which takes seconds. One still
# "launching" after this long lost its worker (a restart or deploy mid-launch).
STALE_LAUNCH_AFTER = timedelta(minutes=10)


def claim_launch(experiment_id: int, now: datetime | None = None) -> bool:
    """Move one scheduled experiment to 'launching'; only one caller can win."""
    now = now or datetime.utcnow()
    session = SessionLocal()
    try:
        experiment = (session.query(Experiment).filter(
            Experiment.id == experiment_id, Experiment.status == 'scheduled',
        ).with_for_update().first())
        if experiment is None:
            return False
        experiment.status = 'launching'
        # launched_at records when the launch started; recovery reads it to
        # tell a launch in progress from one whose worker died.
        experiment.launched_at = now
        experiment.error = None
        session.commit()
        return True
    finally:
        session.close()


def run_claimed_launch(experiment_id: int, resumed: bool = False) -> bool:
    """Enqueue every variant not yet sent and mark the experiment running.

    Variants already enqueued are skipped, so the same call both performs a
    fresh launch and resumes one that was interrupted part-way through.
    """
    session = SessionLocal()
    try:
        experiment = session.get(Experiment, experiment_id)
        if experiment is None or experiment.status != 'launching':
            return False
        user = session.get(User, experiment.user_id)
        campaigns = (session.query(Campaign)
                     .filter(Campaign.experiment_id == experiment.id)
                     .order_by(Campaign.id).all())
        if user is None or not campaigns:
            raise ValueError('Experiment owner or variants are unavailable.')
        for campaign in campaigns:
            session.refresh(campaign)
            if campaign.status != 'draft':
                continue
            try:
                campaign_service.send(session, user, campaign)
            except ValueError:
                # Another worker may have enqueued this variant meanwhile.
                session.rollback()
                session.refresh(campaign)
                if campaign.status != 'draft':
                    continue
                raise
        experiment = session.get(Experiment, experiment_id)
        experiment.status = 'running'
        experiment.error = None
        session.commit()
        return True
    except Exception as error:  # noqa: BLE001
        session.rollback()
        experiment = session.get(Experiment, experiment_id)
        if experiment:
            experiment.status = 'failed'
            # A failed experiment never launched; the claim-time stamp goes.
            experiment.launched_at = None
            reason = str(error)[:1900]
            experiment.error = (
                f'The launch was interrupted and could not be resumed: {reason}'
                if resumed else reason
            )
            session.commit()
        logger.exception('Experiment %s failed to launch: %s', experiment_id, error)
        return False
    finally:
        session.close()


def launch_experiment(experiment_id: int, now: datetime | None = None) -> bool:
    """Launch one scheduled experiment now, in this thread."""
    if not claim_launch(experiment_id, now):
        return False
    return run_claimed_launch(experiment_id)


def _start_background(target, *args) -> None:
    """Run launch work off the request thread (patched to run inline in tests)."""
    threading.Thread(target=target, args=args, name='experiment-launch',
                     daemon=True).start()


def launch_experiment_async(experiment_id: int, now: datetime | None = None) -> bool:
    """Claim a Send-now launch and finish it in the background.

    The request returns while the experiment is 'launching', so the list shows
    Processing. A launch lost to a restart is picked up by recovery.
    """
    if not claim_launch(experiment_id, now):
        return False
    _start_background(run_claimed_launch, experiment_id)
    return True


def recover_stale_launches(now: datetime | None = None) -> int:
    """Resume launches whose worker died; mark them failed if that fails."""
    now = now or datetime.utcnow()
    cutoff = now - STALE_LAUNCH_AFTER
    session = SessionLocal()
    try:
        ids = [row[0] for row in session.query(Experiment.id).filter(
            Experiment.status == 'launching',
            or_(Experiment.launched_at.is_(None), Experiment.launched_at <= cutoff),
        ).order_by(Experiment.id).all()]
    finally:
        session.close()
    recovered = 0
    for experiment_id in ids:
        session = SessionLocal()
        try:
            # Re-check under a lock and restart the clock, so another worker's
            # scheduler does not resume the same launch at the same time.
            experiment = (session.query(Experiment).filter(
                Experiment.id == experiment_id, Experiment.status == 'launching',
                or_(Experiment.launched_at.is_(None), Experiment.launched_at <= cutoff),
            ).with_for_update().first())
            if experiment is None:
                continue
            experiment.launched_at = now
            session.commit()
        finally:
            session.close()
        logger.warning('Resuming interrupted launch of experiment %s.', experiment_id)
        if run_claimed_launch(experiment_id, resumed=True):
            recovered += 1
    return recovered


def run_due(now: datetime | None = None) -> int:
    now = now or datetime.utcnow()
    session = SessionLocal()
    try:
        ids = [row[0] for row in session.query(Experiment.id).filter(
            Experiment.status == 'scheduled', Experiment.scheduled_at <= now,
        ).order_by(Experiment.scheduled_at, Experiment.id).all()]
    finally:
        session.close()
    launched = 0
    for experiment_id in ids:
        if launch_experiment(experiment_id, now):
            launched += 1
    return launched


def _run():
    while not _stop.wait(15):
        try:
            run_due()
            recover_stale_launches()
        except Exception:  # keep the scheduler alive after an infrastructure error
            logger.exception('Experiment scheduler tick failed.')


def start_scheduler():
    global _worker
    if _worker and _worker.is_alive():
        return
    _stop.clear()
    _worker = threading.Thread(target=_run, name='experiment-scheduler', daemon=True)
    _worker.start()


def stop_scheduler():
    _stop.set()
