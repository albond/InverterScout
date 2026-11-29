"""Optional runtime extensions (add-ons) loaded from a directory.

Point ``INVERTERSCOUT_EXTENSIONS_DIR`` at a folder of extensions. Each extension
is a Python module (``name.py``) or package (``name/__init__.py``) that exposes::

    def register(ctx: ExtensionContext) -> None

When the variable is unset or the folder is empty, no extensions load and the
project behaves exactly as before. Extensions live outside the source tree, so a
deployment can add site-specific features without patching the application.

An extension registers what it needs through ``ctx``:

* ``ctx.event_bus`` / ``ctx.state_mgr`` — observe inverter events and state.
* ``ctx.notify_all`` / ``ctx.notify_admin`` — send Telegram messages (both are
  no-ops when Telegram is disabled, so an extension never has to special-case it).
* ``ctx.settings`` — a namespaced view of the encrypted store for this extension.
* ``ctx.add_button`` — add a persistent-keyboard button + handler to the bot.
* ``ctx.add_status_section`` — append a block to the battery status message.
* ``ctx.add_background_task`` — run a coroutine for the process lifetime.
* ``ctx.add_web_page`` — add a page (and a navigation link) to the web interface.
* ``ctx.add_user_feature`` — a per-user switch shown on the admin page for every
  approved user; ``ctx.notify_feature(key, text)`` sends only to approved users who
  have it on (never to blocked users).

The registries are read by the Telegram and polling layers; nothing here imports
them, so this module stays usable with or without aiohttp / python-telegram-bot.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

EXTENSIONS_DIR_ENV = "INVERTERSCOUT_EXTENSIONS_DIR"

# Signatures (documentation only; kept loose so extensions stay simple).
NotifyFn = Callable[[str], Awaitable[None]]
ButtonHandler = Callable[..., Awaitable[None]]
LabelFn = Callable[[str | None], str]
StatusSection = Callable[[dict, str | None], str | None]
TaskFactory = Callable[[], Awaitable[None]]


@dataclass
class ButtonSpec:
    """A persistent-keyboard button contributed by an extension."""

    label: LabelFn
    handler: ButtonHandler


# render(language) -> HTML fragment (str or awaitable str) for the page body.
PageRender = Callable[[str | None], "str | Awaitable[str]"]
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


@dataclass
class FeatureSpec:
    """A per-user feature switch (e.g. "demo.alerts"), on by ``default``."""

    key: str
    label: LabelFn
    default: bool = True


@dataclass
class WebPageSpec:
    """A web page contributed by an extension, served at ``/ext/<slug>``.

    ``render`` returns trusted HTML (the extension's own code) and must escape any
    external data it inserts. ``css`` is served as ``/ext/<slug>.css``: the site's
    Content-Security-Policy forbids inline styles.
    """

    slug: str
    label: LabelFn
    render: PageRender
    icon: str = "clock"
    css: str = ""

    @property
    def href(self) -> str:
        return f"/ext/{self.slug}"

    @property
    def css_href(self) -> str:
        return f"/ext/{self.slug}.css" if self.css else ""


class ExtensionSettings:
    """Namespaced read/write view of the encrypted store for one extension.

    Values live under a single record ``ext:<name>`` as a JSON object, well away
    from the application's own ``settings`` record.
    """

    def __init__(self, name: str) -> None:
        self._record = f"ext:{name}"

    def all(self) -> dict[str, Any]:
        from inverterscout.storage.encrypted import get_store

        value = get_store().get_json(self._record, {})
        return value if isinstance(value, dict) else {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.all().get(key, default)

    def set(self, key: str, value: Any) -> None:
        data = self.all()
        data[key] = value
        from inverterscout.storage.encrypted import get_store

        get_store().set_json(self._record, data)

    def update(self, values: dict[str, Any]) -> None:
        data = self.all()
        data.update(values)
        from inverterscout.storage.encrypted import get_store

        get_store().set_json(self._record, data)


@dataclass
class ExtensionContext:
    """Everything an extension is given at ``register`` time."""

    name: str
    event_bus: Any = None
    state_mgr: Any = None
    notify_all: NotifyFn | None = None
    notify_admin: NotifyFn | None = None
    # notify_feature(feature_key, text): approved users with the feature switched on.
    notify_feature: Callable[[str, str], Awaitable[None]] | None = None

    buttons: list[ButtonSpec] = field(default_factory=list)
    status_sections: list[StatusSection] = field(default_factory=list)
    tasks: list[TaskFactory] = field(default_factory=list)
    web_pages: list[WebPageSpec] = field(default_factory=list)
    features: list[FeatureSpec] = field(default_factory=list)

    @property
    def settings(self) -> ExtensionSettings:
        return ExtensionSettings(self.name)

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(f"inverterscout.ext.{self.name}")

    def add_button(self, label: LabelFn | str, handler: ButtonHandler) -> None:
        """Add a reply-keyboard button shown between Battery and Help.

        ``label`` is either a fixed string or ``label(language) -> str`` so the
        button name can follow the interface language.
        """
        label_fn: LabelFn = label if callable(label) else (lambda _lang, _t=label: _t)
        self.buttons.append(ButtonSpec(label=label_fn, handler=handler))

    def add_status_section(self, section: StatusSection) -> None:
        """Append a block to the battery status message.

        ``section(status, language) -> str | None`` receives the same status dict
        the battery command builds; returning ``None`` or "" adds nothing.
        """
        self.status_sections.append(section)

    def add_background_task(self, factory: TaskFactory) -> None:
        """Run ``factory()`` (a coroutine) for the lifetime of the process."""
        self.tasks.append(factory)

    def add_web_page(
        self,
        slug: str,
        label: LabelFn | str,
        render: PageRender,
        *,
        icon: str = "clock",
        css: str = "",
    ) -> WebPageSpec:
        """Add a page at ``/ext/<slug>`` with a link in the top navigation."""
        if not _SLUG.fullmatch(slug):
            raise ValueError(f"invalid page slug {slug!r}")
        label_fn: LabelFn = label if callable(label) else (lambda _lang, _t=label: _t)
        spec = WebPageSpec(slug=slug, label=label_fn, render=render, icon=icon, css=css)
        self.web_pages.append(spec)
        return spec

    def add_user_feature(self, key: str, label: LabelFn | str, default: bool = True) -> str:
        """Register a per-user switch; returns the full key "<extension>.<key>"."""
        if not _SLUG.fullmatch(key.replace("_", "-")):
            raise ValueError(f"invalid feature key {key!r}")
        label_fn: LabelFn = label if callable(label) else (lambda _lang, _t=label: _t)
        full_key = f"{self.name}.{key}"
        self.features.append(FeatureSpec(key=full_key, label=label_fn, default=default))
        return full_key


# Process-wide registries, filled by load_extensions() and read by the bot/web.
_contexts: list[ExtensionContext] = []
_buttons: list[ButtonSpec] = []
_status_sections: list[StatusSection] = []
_task_factories: list[TaskFactory] = []
_web_pages: list[WebPageSpec] = []
_features: list[FeatureSpec] = []
_loaded = False


def _discover(directory: Path) -> list[str]:
    """Return importable top-level extension names in ``directory``, sorted."""
    names: list[str] = []
    for entry in sorted(directory.iterdir()):
        if entry.name.startswith((".", "_")):
            continue
        if entry.is_dir() and (entry / "__init__.py").is_file():
            names.append(entry.name)
        elif entry.is_file() and entry.suffix == ".py":
            names.append(entry.stem)
    return names


def load_extensions(
    *,
    event_bus: Any = None,
    state_mgr: Any = None,
    notify_all: NotifyFn | None = None,
    notify_admin: NotifyFn | None = None,
    notify_feature: Callable[[str, str], Awaitable[None]] | None = None,
) -> list[ExtensionContext]:
    """Import and register every extension in ``INVERTERSCOUT_EXTENSIONS_DIR``.

    Idempotent: safe to call once per process. A failing extension is logged and
    skipped; it never stops the others or the application.
    """
    global _loaded
    if _loaded:
        return _contexts

    _loaded = True
    raw = os.getenv(EXTENSIONS_DIR_ENV)
    if not raw:
        return _contexts
    directory = Path(raw)
    if not directory.is_dir():
        logger.warning("Extensions directory not found: %s", directory)
        return _contexts

    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

    for name in _discover(directory):
        try:
            module = importlib.import_module(name)
            register = getattr(module, "register", None)
            if not callable(register):
                logger.warning("Extension %s has no register(ctx); skipping", name)
                continue
            ctx = ExtensionContext(
                name=name,
                event_bus=event_bus,
                state_mgr=state_mgr,
                notify_all=notify_all,
                notify_admin=notify_admin,
                notify_feature=notify_feature,
            )
            register(ctx)
        except Exception as exc:  # noqa: BLE001 - one bad extension must not break the app
            logger.exception("Failed to load extension %s: %s", name, exc)
            continue
        _contexts.append(ctx)
        _buttons.extend(ctx.buttons)
        _status_sections.extend(ctx.status_sections)
        _task_factories.extend(ctx.tasks)
        taken = {page.slug for page in _web_pages}
        for page in ctx.web_pages:
            if page.slug in taken:
                logger.warning("Extension %s: page %s already registered", name, page.slug)
                continue
            _web_pages.append(page)
            taken.add(page.slug)
        _features.extend(ctx.features)
        logger.info(
            "Loaded extension %s (%d button(s), %d status section(s), %d task(s), %d page(s))",
            name,
            len(ctx.buttons),
            len(ctx.status_sections),
            len(ctx.tasks),
            len(ctx.web_pages),
        )
    return _contexts


def extension_buttons() -> list[ButtonSpec]:
    return list(_buttons)


def status_sections() -> list[StatusSection]:
    return list(_status_sections)


def background_task_factories() -> list[TaskFactory]:
    return list(_task_factories)


def web_pages() -> list[WebPageSpec]:
    return list(_web_pages)


def user_features() -> list[FeatureSpec]:
    return list(_features)


def reset_for_tests() -> None:
    """Clear the registries (tests only)."""
    global _loaded
    _contexts.clear()
    _buttons.clear()
    _status_sections.clear()
    _task_factories.clear()
    _web_pages.clear()
    _features.clear()
    _loaded = False
