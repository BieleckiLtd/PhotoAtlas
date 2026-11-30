"""Photo spaces: the shared space(s) and each user's personal space.

Mirrors Synology Photos: ``/volume1/photo`` is the shared space and
``/volume1/homes/<user>/Photos`` is each user's personal space. A user sees the
shared space(s) plus their own personal space only.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config

log = logging.getLogger(__name__)

_SAFE = re.compile(r"[^a-z0-9._-]+")


@dataclass(frozen=True)
class Space:
    id: str
    kind: str  # "shared" | "personal"
    owner: str | None
    root: Path
    label: str

    def resolve(self, relpath: str) -> Path | None:
        """Absolute path for a stored relpath, refusing anything outside the root."""
        root = self.root.resolve()
        p = (root / relpath).resolve()
        try:
            p.relative_to(root)
        except ValueError:
            return None
        return p


def discover_spaces(cfg: Config) -> list[Space]:
    spaces: list[Space] = []
    shared = [p for p in cfg.library.shared_dirs if p]
    for path in shared:
        name = Path(path).name or "photo"
        sid = "shared" if len(shared) == 1 else f"shared:{_SAFE.sub('-', name.lower())}"
        label = "Shared" if len(shared) == 1 else f"Shared · {name}"
        spaces.append(Space(sid, "shared", None, Path(path), label))

    homes = cfg.library.homes_dir
    if homes:
        homes_path = Path(homes)
        homes_resolved = homes_path.resolve()
        for user in _home_users(homes_path):
            user_home = homes_path / user
            photos = user_home / cfg.library.personal_subdir
            try:
                if user_home.is_symlink() or not user_home.is_dir():
                    continue
                user_home_resolved = user_home.resolve()
                if user_home_resolved == homes_resolved:
                    continue
                user_home_resolved.relative_to(homes_resolved)
                if not photos.is_dir():
                    continue
                resolved = photos.resolve()
                resolved.relative_to(user_home_resolved)
            except (OSError, ValueError):
                log.warning("Skipping personal space outside user's home directory: %s", photos)
                continue
            spaces.append(Space(f"home:{user.lower()}", "personal", user.lower(), photos, "Personal"))
    return spaces


def _home_users(homes: Path) -> list[str]:
    """Names of the folders under ``homes`` that may hold a personal space.

    On DSM the ``homes`` folder is usually traverse-only for other users, so the
    package user cannot list it. The local user database is then used instead:
    ``<homes>/<user>`` for every regular account (uid >= 1024 on DSM).
    """
    names: dict[str, str] = {}  # lower-case -> actual folder name
    try:
        with os.scandir(homes) as it:
            for entry in it:
                if entry.name.startswith(("@", "#", ".")):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        names.setdefault(entry.name.lower(), entry.name)
                except OSError:
                    continue
    except OSError as exc:
        log.debug("Cannot list homes directory %s (%s); using the user database", homes, exc)
    for user in _local_users():
        names.setdefault(user.lower(), user)
    return sorted(names.values(), key=str.lower)


def _local_users() -> list[str]:
    try:
        import pwd
    except ImportError:  # Windows dev machine
        return []
    return [p.pw_name for p in pwd.getpwall() if p.pw_uid >= 1024 and not p.pw_name.startswith(("@", "#", "."))]


def group_members(group: str) -> set[str]:
    """Lower-cased members of a local group (e.g. DSM "administrators")."""
    try:
        import grp
    except ImportError:
        return set()
    try:
        return {m.lower() for m in grp.getgrnam(group).gr_mem}
    except KeyError:
        return set()


def _denied(path: Path) -> bool:
    """True when the folder exists but PhotoAtlas may not list it."""
    try:
        with os.scandir(path) as it:
            next(it, None)
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def unreadable_folders(cfg: Config, spaces: list[Space], username: str) -> list[dict]:
    """Folders of this user's spaces that PhotoAtlas has no permission to read.

    Includes the user's own Photos folder when it exists but isn't reachable at all
    (it then never became a space).
    """
    out = [{"label": s.label, "path": str(s.root), "kind": s.kind} for s in spaces if _denied(s.root)]
    if cfg.library.homes_dir and not any(s.kind == "personal" for s in spaces):
        photos = Path(cfg.library.homes_dir) / username / cfg.library.personal_subdir
        try:
            photos.stat()
        except PermissionError:
            out.append({"label": "Personal", "path": str(photos), "kind": "personal"})
        except OSError:
            pass
    return out


def visible_spaces(spaces: list[Space], username: str) -> list[Space]:
    username = username.lower()
    return [s for s in spaces if s.kind == "shared" or s.owner == username]
