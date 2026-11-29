"""Per-user switches for optional features contributed by extensions.

Stored in the encrypted record ``telegram.user_features`` as
``{"<chat_id>": {"<extension>.<feature>": true|false}}``. A user without an explicit
choice gets the feature's default (see ``inverterscout.extensions.FeatureSpec``).
The admin page edits the switches; extensions read them when sending.
"""

from __future__ import annotations

RECORD = "telegram.user_features"


def _store():
    from inverterscout.storage.encrypted import get_store

    return get_store()


def load() -> dict[str, dict[str, bool]]:
    value = _store().get_json(RECORD, {})
    return value if isinstance(value, dict) else {}


def is_enabled(chat_id: int, key: str, default: bool = True) -> bool:
    choice = load().get(str(chat_id), {}).get(key)
    return default if choice is None else bool(choice)


def set_enabled(chat_id: int, key: str, value: bool) -> None:
    data = load()
    data.setdefault(str(chat_id), {})[key] = bool(value)
    _store().set_json(RECORD, data)
