"""BaseService: a service owns a unit of work, not a request.

Services take plain values and return plain values. They never see a Request,
never build a Response, and never import DRF -- which is what lets the same
service be called from a view, a management command or the reconciler thread.
"""
from __future__ import annotations

import logging


class BaseService:
    """Gives every service a logger named after its own class."""

    def __init__(self) -> None:
        self.log = logging.getLogger(type(self).__module__ + "." + type(self).__name__)
