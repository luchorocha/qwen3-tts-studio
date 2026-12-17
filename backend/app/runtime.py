"""Shared runtime singletons (worker + scheduler) populated in main lifespan."""
from __future__ import annotations

worker = None
scheduler = None
started_at: str = ""
