"""Config editing for the web UI, on top of the CUI's ``ConfigStore`` and schema.

The browser never sends a whole config. It sends the edits it made, in order, as ``ops``
(``[[key, value], ...]``), always relative to the file on disk. The server replays them on a
fresh ``ConfigStore``, so the store's own rules (validation, "combat on forces ship rotation
and passive repair off", unknown keys kept as they are) apply exactly as in the CUI, and a
preview and the save that follows it produce the same result.

Each answer carries ``version`` (the file's mtime in ns, ``None`` for a file that does not
exist yet), as a string. A save names the version it was based on, so a file changed meanwhile (by the
CUI, by hand) is not overwritten silently.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any, Optional

from cui import i18n
from cui.schema import MODULES, SCHEMA, Field, groups_of
from cui.store import ConfigLoadError, ConfigStore, ConfigValidationError

from .translations import TRANSLATIONS

GROUP_TITLES = {
    "basic": "Basic",
    "fatigue": "Fatigue",
    "repair": "Repair",
    "routing": "Routing",
    "lbas": "LBAS",
    "ports": "Ports",
    "fleets": "Fleets",
    "resources": "Resources",
    "build": "Construction",
    "develop": "Development",
}


DEFAULT_LANGUAGE = "zh"


@contextlib.contextmanager
def language(lang: Optional[str]):
    """Field labels, help and validation messages in ``lang`` while the block runs.

    They come from the CUI's ``i18n.t`` / ``i18n.field_text``, which follow the module's current
    language; the CUI keeps that at English, so the web UI switches it to its own translation
    for the duration of a request and back. (Requests run one at a time on the event loop and
    nothing in the block awaits, so they do not interleave.)
    """
    if lang not in TRANSLATIONS:
        lang = DEFAULT_LANGUAGE
    data = TRANSLATIONS[lang]
    if data is None:
        yield
        return
    name = "web_" + lang  # a name no cui/locales file uses
    i18n._cache[name] = data
    previous = i18n._current
    i18n._current = name
    try:
        yield
    finally:
        i18n._current = previous


class ConfigError(Exception):
    """A request the config cannot be changed by; ``status`` is the HTTP status to answer."""

    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


def _field_info(field: Field) -> dict[str, Any]:
    return {
        "key": field.key,
        "module": field.module,
        "kind": field.kind.value,
        "default": field.make_default(),
        "label": field.label,
        "help": field.help,
        "group": field.group,
        # list(): ship rotation profiles are read from their file each time
        "choices": list(field.choices),
        "nullable": field.nullable,
        "min": field.min,
        "max": field.max,
        "pattern": field.pattern,
        "lengths": list(field.lengths),
        "advanced": field.advanced,
        "danger": field.danger,
    }


def schema_info() -> dict[str, Any]:
    return {
        "fields": [_field_info(f) for f in SCHEMA.values()],
        "modules": [
            {
                "name": m,
                "groups": [
                    {"name": g, "title": GROUP_TITLES.get(g, g.capitalize())}
                    for g in groups_of(m)
                ],
            }
            for m in MODULES
        ],
    }


def _issues(store: ConfigStore) -> list[dict[str, Any]]:
    return [
        {"level": i.level, "keys": list(i.keys), "message": i.message}
        for i in store.issues()
    ]


def _added_items(old: Any, new: Any) -> list[Any]:
    old_set = {str(x) for x in old} if isinstance(old, list) else set()
    return [x for x in new if str(x) not in old_set] if isinstance(new, list) else []


def _needs_danger_confirm(field: Field, old: Any, new: Any) -> bool:
    """Like the CUI: only turning a risky setting on (or adding an item to it) needs a confirmation."""
    if not field.danger:
        return False
    if isinstance(new, list):
        return bool(_added_items(old, new))
    return bool(new) and new != old


@contextlib.contextmanager
def _guard():
    """Turn an unexpected failure in the CUI's config code into a readable error, not a bare 500."""
    try:
        yield
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(
            500, f"config code failed: {type(exc).__name__}: {exc}"
        ) from exc


class ConfigService:
    def __init__(
        self, config_path: os.PathLike | str, template_path: os.PathLike | str | None
    ) -> None:
        self.config_path = Path(config_path)
        self.template_path = Path(template_path) if template_path else None

    def version(self) -> Optional[str]:
        # a string: mtime in ns is beyond the integers JavaScript holds exactly
        try:
            return str(os.stat(self.config_path).st_mtime_ns)
        except FileNotFoundError:
            return None

    def _load(self) -> ConfigStore:
        try:
            return ConfigStore(self.config_path, self.template_path)
        except ConfigLoadError as exc:
            raise ConfigError(500, str(exc)) from exc

    def _apply(self, store: ConfigStore, ops: Any) -> list[str]:
        if not isinstance(ops, list):
            raise ConfigError(422, "ops must be a list of [key, value]")
        forced: list[str] = []
        for op in ops:
            if not (isinstance(op, list) and len(op) == 2 and isinstance(op[0], str)):
                raise ConfigError(422, f"bad op {op!r}: expected [key, value]")
            key, value = op
            if key not in SCHEMA and key not in store:
                raise ConfigError(422, f"unknown config key: {key}")
            store.set(key, value)
            forced += store.pop_forced()
        return forced

    def _state(self, store: ConfigStore, forced: list[str]) -> dict[str, Any]:
        values = store.as_dict()
        return {
            "path": str(self.config_path),
            "version": self.version(),
            "is_new_file": store.is_new_file,
            "values": values,
            "unknown_keys": [k for k in values if k not in SCHEMA],
            "changed_keys": store.changed_keys(),
            "issues": _issues(store),
            "forced": forced,
        }

    # ------------------------------------------------------------------ #
    def get(self) -> dict[str, Any]:
        with _guard():
            store = self._load()
            return self._state(store, store.pop_forced())

    def preview(self, ops: Any) -> dict[str, Any]:
        with _guard():
            store = self._load()
            store.pop_forced()  # notes from loading are reported by get()
            return self._state(store, self._apply(store, ops))

    def save(
        self, ops: Any, *, base_version: Any, confirm_danger: bool = False
    ) -> dict[str, Any]:
        with _guard():
            return self._save(ops, base_version, confirm_danger)

    def _save(
        self, ops: Any, base_version: Any, confirm_danger: bool
    ) -> dict[str, Any]:
        if base_version != self.version():
            raise ConfigError(
                409,
                {
                    "code": "conflict",
                    "message": f"{self.config_path.name} was changed since it was loaded",
                },
            )
        store = self._load()
        store.pop_forced()
        before = store.as_dict()
        forced = self._apply(store, ops)
        risky = [
            key
            for key in store.changed_keys()
            if key in SCHEMA
            and _needs_danger_confirm(SCHEMA[key], before.get(key), store.get(key))
        ]
        if risky and not confirm_danger:
            raise ConfigError(
                409,
                {
                    "code": "confirm_danger",
                    "keys": risky,
                    "message": "risky settings changed: " + ", ".join(risky),
                },
            )
        if not store.changed_keys() and not store.is_new_file:
            return {**self._state(store, forced), "saved": False}
        try:
            store.save()
        except ConfigValidationError as exc:
            raise ConfigError(
                422,
                {
                    "code": "invalid",
                    "message": f"{len(exc.issues)} error(s), not saved",
                    "issues": [
                        {"level": i.level, "keys": list(i.keys), "message": i.message}
                        for i in exc.issues
                    ],
                },
            ) from exc
        except OSError as exc:
            raise ConfigError(500, f"write failed: {exc}") from exc
        return {**self._state(store, forced), "saved": True}
