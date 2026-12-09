"""Thin ASGI entry point for uvicorn app:app."""

from lore.api import app
from lore.db import db, metadata

__all__ = ["app", "db", "metadata"]
