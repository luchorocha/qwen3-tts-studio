"""Persisted app settings.

Kept out of ``config`` because the worker imports ``config`` without the API
stack; settings need SQLite (``app.db``).
"""
from __future__ import annotations

from . import db
from .config import DEFAULT_BASE_MODEL, MODEL_REGISTRY

DEFAULT_BASE_KEY = "default_base_model"


def get_default_base_model() -> str:
    """Configured default cloning engine; falls back to the shipped default.

    The stored value is re-validated on every read so a model that was removed
    from the registry can never become the default.
    """
    stored = db.get_setting(DEFAULT_BASE_KEY)
    if stored and stored in MODEL_REGISTRY and MODEL_REGISTRY[stored]["kind"] == "base":
        return stored
    return DEFAULT_BASE_MODEL


def set_default_base_model(model_id: str) -> str:
    """Persist ``model_id`` as the default cloning engine (caller validates)."""
    db.set_setting(DEFAULT_BASE_KEY, model_id)
    return model_id
