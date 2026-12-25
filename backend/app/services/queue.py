"""Publish background work. Call these after commit, so a worker never sees missing rows."""

import logging
import uuid

from kombu.exceptions import OperationalError as BrokerError

logger = logging.getLogger("signoff.queue")


def _publish(task: str, *args: str) -> None:
    from app.worker import celery_app

    try:
        celery_app.send_task(f"signoff.{task}", args=list(args))
    except BrokerError:
        # Executions and documents are picked up later by the sweeper; users can resend emails.
        logger.exception("Could not reach the queue for %s", task)


def run_execution(execution_id: uuid.UUID) -> None:
    _publish("run_execution", str(execution_id))


def index_document(document_id: uuid.UUID) -> None:
    _publish("index_document", str(document_id))


def send_email(to: str, subject: str, body: str) -> None:
    _publish("send_email", to, subject, body)
