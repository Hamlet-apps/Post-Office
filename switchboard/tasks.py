"""Celery tasks for Switchboard deliveries. Without Redis they are plain function calls (see events.dispatch)."""
from celery import shared_task


@shared_task(name="switchboard.tasks.deliver")
def deliver(delivery_id):
    """The first try of one delivery."""
    from .events import attempt

    return attempt(delivery_id)


@shared_task(name="switchboard.tasks.deliver_due")
def deliver_due():
    """Beat, every 5 seconds: deliveries whose next try is due."""
    from .events import deliver_due as run

    return run()


@shared_task(name="switchboard.tasks.prune")
def prune():
    """Beat, daily: trim the delivery log and the idempotency records."""
    from .events import prune as run

    return run()
