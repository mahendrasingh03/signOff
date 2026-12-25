"""Celery application: background executions, document indexing, email and the sweeper."""

import logging
import uuid

from celery import Celery
from celery.signals import setup_logging, worker_process_init

from app.config import get_settings
from app.db import engine, session_scope
from app.logs import configure_logging
from app.models import Document, StoredFile
from app.services import executions, queue
from app.services.knowledge import index_document
from app.services.mail import NotSent, send_email

settings = get_settings()
logger = logging.getLogger("signoff.worker")

celery_app = Celery("signoff", broker=settings.redis_url)
celery_app.conf.update(
    task_ignore_result=True,
    # Acknowledge after the work, so a message survives a dead worker. Tasks are safe to repeat.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # Longer than any execution may run, or Redis would deliver long tasks a second time.
    broker_transport_options={"visibility_timeout": 3 * 3600},
    beat_schedule={"sweep": {"task": "signoff.sweep", "schedule": 30.0}},
    timezone="UTC",
)


@setup_logging.connect
def _logging(**_: object) -> None:
    configure_logging(settings.log_level)


@worker_process_init.connect
def _forked(**_: object) -> None:
    engine.dispose(close=False)  # connections must not be shared between processes


@celery_app.task(name="signoff.run_execution")
def run_execution_task(execution_id: str) -> None:
    from app.engine.runner import run_execution

    run_execution(uuid.UUID(execution_id))


@celery_app.task(name="signoff.index_document")
def index_document_task(document_id: str) -> None:
    key = uuid.UUID(document_id)
    try:
        with session_scope() as db:
            document = db.get(Document, key)
            if document is None or document.status != "PROCESSING":
                return
            file = db.get(StoredFile, document.file_id)
            assert file is not None
            index_document(db, document, file)
    # Parsers raise many error types for damaged files. The document must show the failure.
    except Exception as error:
        logger.exception("Indexing failed")
        message = str(error) if isinstance(error, ValueError) else "The file could not be read"
        with session_scope() as db:
            document = db.get(Document, key)
            if document is not None:
                document.status, document.error = "FAILED", message[:500]


@celery_app.task(name="signoff.send_email", bind=True, max_retries=5)
def send_email_task(self, to: str, subject: str, body: str) -> None:  # type: ignore[no-untyped-def]
    """Account email: verification, reset and invitations. Agents' email goes via approvals."""
    try:
        send_email(to, subject, body)
    except NotSent as error:
        raise self.retry(exc=error, countdown=30 * 2**self.request.retries) from error


@celery_app.task(name="signoff.sweep")
def sweep_task() -> None:
    with session_scope() as db:
        waiting = executions.sweep(db)
        documents = executions.stale_documents(db)
    for execution_id in waiting:
        queue.run_execution(execution_id)
    for document_id in documents:
        queue.index_document(document_id)
