import os

from app import create_app
from app.services.job_queue import run_worker


if __name__ == "__main__":
    application = create_app()
    run_worker(application, poll_interval=application.config.get("JOB_POLL_INTERVAL", 2))
