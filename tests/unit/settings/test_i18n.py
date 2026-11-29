"""Locale catalog contract tests."""

import json

import pytest

from inverterscout.settings import i18n
from inverterscout.settings.i18n import (
    SUPPORTED_LANGUAGES,
    register_extra_locales,
    text_direction,
    translate,
    validate_catalog_placeholders,
    validate_catalogs,
)


@pytest.fixture
def extra_locales(tmp_path):
    yield tmp_path
    for code in list(i18n._extra_catalog_paths):
        i18n._extra_catalog_paths.pop(code)
        SUPPORTED_LANGUAGES.pop(code, None)
    i18n._load_catalog.cache_clear()


def test_extra_locale_directory_adds_a_language_with_english_fallback(extra_locales):
    catalog = {"_meta": {"name": "Testish", "direction": "rtl"}, "nav.status": "Statusz"}
    (extra_locales / "xx.json").write_text(json.dumps(catalog), encoding="utf-8")

    assert register_extra_locales(extra_locales) == ["xx"]
    assert SUPPORTED_LANGUAGES["xx"] == {"name": "Testish", "direction": "rtl"}
    assert text_direction("xx") == "rtl"
    assert translate("nav.status", language="xx") == "Statusz"
    assert translate("telegram.button_help", language="xx") == translate(
        "telegram.button_help", language="en"
    )
    assert "_meta" not in i18n._load_catalog("xx")


def test_extra_locales_cannot_replace_built_ins_or_use_invalid_codes(extra_locales):
    (extra_locales / "en.json").write_text(json.dumps({"nav.status": "X"}), encoding="utf-8")
    (extra_locales / "Bad_Code.json").write_text("{}", encoding="utf-8")
    (extra_locales / "yy.json").write_text("not json", encoding="utf-8")

    assert register_extra_locales(extra_locales) == []
    assert translate("nav.status", language="en") != "X"
    assert "yy" not in SUPPORTED_LANGUAGES


def test_missing_extra_locale_directory_is_ignored(tmp_path):
    assert register_extra_locales(tmp_path / "missing") == []
    assert register_extra_locales(None) == []


def test_all_supported_catalogs_have_the_english_keys():
    assert validate_catalogs() == {
        language: [] for language in SUPPORTED_LANGUAGES if language != "en"
    }


def test_translations_preserve_every_format_placeholder():
    assert validate_catalog_placeholders() == {
        language: [] for language in SUPPORTED_LANGUAGES if language != "en"
    }


def test_arabic_uses_rtl_and_other_languages_use_ltr():
    assert text_direction("ar") == "rtl"
    assert all(text_direction(code) == "ltr" for code in SUPPORTED_LANGUAGES if code != "ar")


def test_unknown_key_is_visible_for_translator_debugging():
    assert translate("missing.translation.key", language="en") == "missing.translation.key"


def test_telegram_help_keeps_stable_command_names_in_every_language():
    command_names = (
        "start",
        "stop",
        "battery",
        "help",
        "devices",
        "device_on",
        "device_off",
    )
    for language in SUPPORTED_LANGUAGES:
        help_text = translate("telegram.help_full", language=language)
        assert all(f"/{command}" in help_text for command in command_names)


def test_non_english_telegram_statuses_have_no_known_english_placeholders():
    forbidden_fragments = ("LOW VOLTAGE", "UNAVAILABLE", "RUNNING", "10 seconds")
    keys = (
        "telegram.alert_no_consumption",
        "telegram.source_low_voltage",
        "telegram.source_no_grid",
        "telegram.generator_running",
    )
    for language in SUPPORTED_LANGUAGES:
        if language == "en":
            continue
        for key in keys:
            text = translate(key, language=language)
            assert not any(fragment in text for fragment in forbidden_fragments)
