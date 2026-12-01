"""Tests for the optional extension host (inverterscout.extensions)."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from inverterscout import extensions


@pytest.fixture(autouse=True)
def _clean_registry():
    extensions.reset_for_tests()
    yield
    extensions.reset_for_tests()


def _write(dir_path: Path, name: str, body: str) -> None:
    dir_path.mkdir(parents=True, exist_ok=True)
    (dir_path / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")


def test_no_env_var_is_a_noop(monkeypatch):
    monkeypatch.delenv(extensions.EXTENSIONS_DIR_ENV, raising=False)
    assert extensions.load_extensions() == []
    assert extensions.extension_buttons() == []
    assert extensions.status_sections() == []
    assert extensions.background_task_factories() == []


def test_missing_directory_is_a_noop(monkeypatch, tmp_path):
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path / "nope"))
    assert extensions.load_extensions() == []


def test_registers_button_section_and_task(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_ok_sample",
        """
        async def _handler(update, context):
            return None

        async def _task():
            return None

        def register(ctx):
            ctx.add_button(lambda lang: "📅", _handler)
            ctx.add_status_section(lambda status, lang: "extra line")
            ctx.add_background_task(_task)
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))

    contexts = extensions.load_extensions(event_bus="BUS")
    assert [c.name for c in contexts] == ["ext_ok_sample"]
    assert contexts[0].event_bus == "BUS"

    buttons = extensions.extension_buttons()
    assert len(buttons) == 1
    assert buttons[0].label("uk") == "📅"
    section = extensions.status_sections()[0]
    assert section({}, "uk") == "extra line"
    assert len(extensions.background_task_factories()) == 1


def test_load_is_idempotent(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_once_sample",
        """
        def register(ctx):
            ctx.add_status_section(lambda status, lang: "x")
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    extensions.load_extensions()
    extensions.load_extensions()
    assert len(extensions.status_sections()) == 1


def test_broken_extension_is_skipped(monkeypatch, tmp_path):
    _write(tmp_path, "ext_broken_sample", "def register(ctx):\n    raise RuntimeError('boom')\n")
    _write(
        tmp_path,
        "ext_good_sample",
        """
        def register(ctx):
            ctx.add_status_section(lambda status, lang: "ok")
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    contexts = extensions.load_extensions()
    assert [c.name for c in contexts] == ["ext_good_sample"]
    assert len(extensions.status_sections()) == 1


def test_module_without_register_is_skipped(monkeypatch, tmp_path):
    _write(tmp_path, "ext_noreg_sample", "X = 1\n")
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    assert extensions.load_extensions() == []


def test_registers_web_page(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_page_sample",
        """
        def register(ctx):
            ctx.add_web_page("demo", lambda lang: "Demo", lambda lang: "<p>hi</p>",
                             css=".x{color:red}")
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    extensions.load_extensions()
    pages = extensions.web_pages()
    assert [p.href for p in pages] == ["/ext/demo"]
    assert pages[0].css_href == "/ext/demo.css"
    assert pages[0].label("uk") == "Demo"


def test_invalid_page_slug_skips_the_extension(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_badslug_sample",
        """
        def register(ctx):
            ctx.add_web_page("../etc", "x", lambda lang: "")
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    assert extensions.load_extensions() == []
    assert extensions.web_pages() == []


def test_extension_button_sits_between_battery_and_help(monkeypatch):
    from inverterscout.interfaces import telegram
    from inverterscout.settings.i18n import translate

    async def handler(update, context):
        return None

    monkeypatch.setattr(
        extensions, "extension_buttons", lambda: [extensions.ButtonSpec(lambda lang: "X", handler)]
    )
    row = [str(getattr(b, "text", b)) for b in telegram.main_keyboard("en").keyboard[0]]
    assert row == [
        translate("telegram.button_battery", language="en"),
        "X",
        translate("telegram.button_help", language="en"),
    ]


async def test_extension_line_sits_between_estimate_and_updated(monkeypatch):
    import time
    from unittest.mock import AsyncMock, MagicMock

    from inverterscout.core.state import GeneratorState, GridState
    from inverterscout.interfaces import telegram
    from inverterscout.settings.i18n import translate
    from tests.conftest import no_grid_data

    data = no_grid_data(soc=90, battery_discharge=300)
    grid = GridState(status="grid_off", grid_lost_time=time.time() - 3600, soc_at_grid_lost=96)
    bus = MagicMock()
    bus.request = AsyncMock(
        return_value={
            "last_data": data,
            "last_data_time": time.time(),
            "grid": grid,
            "generator": GeneratorState(),
        }
    )
    monkeypatch.setattr(telegram, "event_bus", bus)
    monkeypatch.setattr(
        extensions, "status_sections", lambda: [lambda status, lang: "EXTENSION LINE"]
    )
    params = {"floor_soc": 13, "house_rate_pct_h": 6.0, "blend_tau_hours": 3.0}
    monkeypatch.setattr("inverterscout.settings.forecast.load_params", lambda: params)
    chat_id = 424242
    telegram.sub_mgr.subscribers.add(chat_id)
    try:
        update = MagicMock()
        update.effective_chat.id = chat_id
        update.message.reply_text = AsyncMock()
        await telegram.cmd_battery(update, MagicMock())
    finally:
        telegram.sub_mgr.subscribers.discard(chat_id)

    text = update.message.reply_text.await_args.args[0]
    lines = text.splitlines()
    estimate_prefix = translate("telegram.estimate_until", remaining="X", until="Y").strip()[:3]
    estimate_index = next(i for i, line in enumerate(lines) if line.startswith(estimate_prefix))
    assert lines[estimate_index + 1] == "EXTENSION LINE"
    assert lines[estimate_index + 2].startswith("_")  # the "updated N s ago" line comes last


def test_registers_user_feature_with_namespaced_key(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_feature_sample",
        """
        def register(ctx):
            ctx.key = ctx.add_user_feature("alerts", lambda lang: "Alerts", default=False)
        """,
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    extensions.load_extensions()
    features = extensions.user_features()
    assert [f.key for f in features] == ["ext_feature_sample.alerts"]
    assert features[0].default is False
    assert features[0].label("uk") == "Alerts"


def test_invalid_feature_key_skips_the_extension(monkeypatch, tmp_path):
    _write(
        tmp_path,
        "ext_badfeature_sample",
        "def register(ctx):\n    ctx.add_user_feature('a b', 'x')\n",
    )
    monkeypatch.setenv(extensions.EXTENSIONS_DIR_ENV, str(tmp_path))
    assert extensions.load_extensions() == []
    assert extensions.user_features() == []


async def test_notify_feature_respects_switches_and_never_reaches_blocked(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from inverterscout.interfaces import telegram
    from inverterscout.settings import user_features as store

    store._store().delete(store.RECORD)
    app = MagicMock()
    app.bot.send_message = AsyncMock()
    monkeypatch.setattr(telegram, "_telegram_app", app)
    monkeypatch.setattr(telegram, "main_keyboard", lambda *a, **k: None)
    monkeypatch.setattr(telegram.sub_mgr, "subscribers", {1, 2, 3})
    monkeypatch.setattr(telegram.sub_mgr, "blocked", {3})
    monkeypatch.setattr(
        extensions,
        "user_features",
        lambda: [
            extensions.FeatureSpec("x.on", lambda lang: "On"),
            extensions.FeatureSpec("x.off", lambda lang: "Off", default=False),
        ],
    )
    try:
        store.set_enabled(2, "x.on", False)
        store.set_enabled(3, "x.on", True)  # blocked: must still get nothing
        await telegram.notify_feature("x.on", "hello")
        assert {c.kwargs["chat_id"] for c in app.bot.send_message.await_args_list} == {1}

        app.bot.send_message.reset_mock()
        store.set_enabled(2, "x.off", True)
        await telegram.notify_feature("x.off", "hi")
        assert {c.kwargs["chat_id"] for c in app.bot.send_message.await_args_list} == {2}
    finally:
        store._store().delete(store.RECORD)
