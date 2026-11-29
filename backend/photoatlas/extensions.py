"""Optional runtime extension loader.

Extensions can be specified via the ``PHOTOATLAS_EXT`` environment variable
(comma-separated Python module names) or auto-loaded if ``photoatlas_personal``
is present on ``sys.path``.

Each extension module may define any of:
  - ``configure(cfg)``: validate/parse extra sections from ``cfg.raw`` into ``cfg.ext``
  - ``init_db(conn)``: create extra SQLite tables during database initialization
  - ``setup_app(ctx)``: register extra FastAPI routes, middleware, and config fields
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
from types import ModuleType

log = logging.getLogger(__name__)


def load_extensions() -> list[ModuleType]:
    raw = os.environ.get("PHOTOATLAS_EXT", "").strip()
    names = [n.strip() for n in raw.split(",") if n.strip()] if raw else []
    if not names and importlib.util.find_spec("photoatlas_personal") is not None:
        names = ["photoatlas_personal"]
    mods: list[ModuleType] = []
    for name in names:
        try:
            mods.append(importlib.import_module(name))
        except Exception:
            log.exception("Failed to load PhotoAtlas extension %r", name)
            raise
    return mods
