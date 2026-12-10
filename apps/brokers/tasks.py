"""Celery tasks for daily broker & floorsheet synchronization."""

from celery import shared_task

from apps.brokers.services import sync_brokers, sync_floorsheet


@shared_task(name="brokers.sync_daily_floorsheet")
def sync_daily_floorsheet_task():
    sync_brokers()
    return sync_floorsheet()
