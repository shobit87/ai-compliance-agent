"""Gunicorn settings for the production container."""

import os

bind = f"0.0.0.0:{os.getenv('PORT', '8000')}"
worker_class = "uvicorn_worker.UvicornWorker"

# One worker on purpose. Run state (the LangGraph checkpointer and the live event list)
# is held in process memory, so a second worker would not see a run started on the first.
# To scale out: move the checkpointer to Postgres or Redis, move run events to a shared
# store, then raise WEB_CONCURRENCY. Until then, scale by running more containers behind
# session affinity, or keep one replica.
workers = int(os.getenv("WEB_CONCURRENCY", "1"))

timeout = 120
graceful_timeout = 30
keepalive = 5
accesslog = "-"
errorlog = "-"
