"""Web server contract tests for the public interface."""

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp_jinja2
import jinja2
import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from inverterscout.core.state import EventBus
from inverterscout.devtools.showcase import (
    ShowcaseConsumptionMonitor,
    ShowcaseDeviceManager,
    ShowcaseScenarioEngine,
    ShowcaseSettings,
    ShowcaseStateManager,
    ShowcaseSubscriberManager,
)
from inverterscout.interfaces import web as web_server
from inverterscout.interfaces.web import NAV_LINKS, _build_status_json


@dataclass
class FakeInverterData:
    power_source: str = "grid"
    on_battery: bool = False
    soc: int = 80
    battery_voltage: float = 52.0
    grid_voltage: float = 220.0
    grid_frequency: float = 50.0
    house_power: int = 500
    grid_power_import: int = 400
    grid_power_export: int = 0
    total_pv_power: int = 300
    battery_charge: int = 0
    battery_discharge: int = 0
    generator_on: bool = False
    gen_voltage: float = 0.0
    gen_power: int = 0


@dataclass
class FakeGridState:
    grid_lost_time: float = 0
    grid_restored_time: float = 0


@dataclass
class FakeGeneratorState:
    status: str = "gen_off"


def status_response(data=None, grid=None, generator=None):
    return {
        "last_data": data,
        "last_data_time": time.time() if data else 0,
        "grid": grid,
        "generator": generator,
        "poll_count": 42,
        "error_count": 1,
        "last_error": None,
    }


@pytest_asyncio.fixture
async def client(monkeypatch):
    event_bus = MagicMock()
    event_bus.subscribe = MagicMock()
    event_bus.unsubscribe = MagicMock()
    event_bus.request = AsyncMock(
        return_value=status_response(FakeInverterData(), FakeGridState(), FakeGeneratorState())
    )

    state_manager = MagicMock()
    state_manager.grid = FakeGridState()

    device_manager = MagicMock()
    device_manager.devices = {}
    device_manager.list_devices.return_value = []
    device_manager.get_log.return_value = []

    scenario_engine = MagicMock()
    scenario_engine.list_scenarios.return_value = []

    monkeypatch.setattr(web_server, "_test_tcp_connect", lambda *args: "OK")
    app = await web_server.start_web_server(
        event_bus,
        state_manager,
        telegram_app=None,
        device_mgr=device_manager,
        scenario_engine=scenario_engine,
        start_site=False,
    )
    test_client = TestClient(TestServer(app))
    await test_client.start_server()
    try:
        yield test_client
    finally:
        await test_client.close()


@pytest_asyncio.fixture
async def showcase_client():
    event_bus = EventBus()
    state_manager = ShowcaseStateManager(event_bus)
    device_manager = ShowcaseDeviceManager(event_bus)
    subscriber_manager = ShowcaseSubscriberManager()
    settings = ShowcaseSettings()
    app = await web_server.start_web_server(
        event_bus,
        state_manager,
        telegram_app=None,
        device_mgr=device_manager,
        scenario_engine=ShowcaseScenarioEngine(),
        consumption_monitor=ShowcaseConsumptionMonitor(device_manager),
        subscriber_mgr=subscriber_manager,
        telegram_mode="enabled",
        settings_loader=settings.load,
        settings_saver=settings.save,
        tcp_tester=lambda *_: "SHOWCASE",
        language="en",
        showcase_mode=True,
        start_site=False,
    )
    test_client = TestClient(TestServer(app))
    await test_client.start_server()
    try:
        yield test_client, device_manager, subscriber_manager, settings
    finally:
        await test_client.close()


def test_all_templates_parse():
    template_dir = Path(web_server.__file__).parents[1] / "resources" / "templates"
    environment = jinja2.Environment(loader=jinja2.FileSystemLoader(template_dir))
    for path in template_dir.glob("*.html"):
        environment.get_template(path.name)


def test_navigation_includes_settings_and_local_access_management():
    assert len(NAV_LINKS) == 5
    assert ("/admin", "nav.access") in NAV_LINKS
    assert ("/settings", "nav.settings") in NAV_LINKS
    assert all(path.startswith("/") for path, _ in NAV_LINKS)


@pytest.mark.asyncio
async def test_status_page_renders_with_security_headers(client):
    response = await client.get("/")
    body = await response.text()

    assert response.status == 200
    assert "InverterScout" in body
    assert "80%" in body
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in response.headers["Content-Security-Policy"]


@pytest.mark.asyncio
async def test_status_page_translates_dynamic_values_for_requested_language():
    event_bus = EventBus()
    state_manager = ShowcaseStateManager(event_bus)
    device_manager = ShowcaseDeviceManager(event_bus)
    subscriber_manager = ShowcaseSubscriberManager()
    settings = ShowcaseSettings()
    app = await web_server.start_web_server(
        event_bus,
        state_manager,
        telegram_app=None,
        device_mgr=device_manager,
        scenario_engine=ShowcaseScenarioEngine(),
        consumption_monitor=ShowcaseConsumptionMonitor(device_manager),
        subscriber_mgr=subscriber_manager,
        telegram_mode="enabled",
        settings_loader=settings.load,
        settings_saver=settings.save,
        tcp_tester=lambda *_: "SHOWCASE",
        language="ar",
        showcase_mode=True,
        start_site=False,
    )
    test_client = TestClient(TestServer(app))
    await test_client.start_server()
    try:
        response = await test_client.get("/")
        body = await response.text()
    finally:
        await test_client.close()

    assert response.status == 200
    assert 'lang="ar" dir="rtl"' in body
    assert '<span class="brand-name" dir="ltr">Inverter' in body
    assert "الشبكة متاحة" in body
    assert "متوقف" in body
    assert "Grid available" not in body
    assert ">stopped<" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/admin", "/devices", "/settings"])
async def test_primary_pages_render(client, path):
    response = await client.get(path)
    assert response.status == 200
    assert "InverterScout" in await response.text()


@pytest.mark.asyncio
async def test_settings_never_echo_stored_credentials(client, monkeypatch):
    private_values = {
        "tapo_username": "private-account-id",
        "tapo_password": "private-tapo-password",
        "tuya_access_id": "private-tuya-id",
        "tuya_access_secret": "private-tuya-secret",
        "language": "en",
        "timezone": "UTC",
        "tuya_region": "eu-w",
    }
    monkeypatch.setattr(web_server, "load_settings", lambda: private_values.copy())

    response = await client.get("/settings")
    body = await response.text()

    assert response.status == 200
    assert "private-account-id" not in body
    assert "private-tapo-password" not in body
    assert "private-tuya-id" not in body
    assert "private-tuya-secret" not in body
    assert 'autocomplete="new-password"' in body
    assert 'name="timezone"' in body
    assert 'list="timezones"' in body
    assert '<datalist id="timezones"' in body
    assert '<option value="Europe/Kyiv">Europe/Kyiv</option>' in body
    assert '<option value="eu-w" selected>EU-W</option>' in body
    for region in web_server.SUPPORTED_TUYA_CLOUD_REGIONS:
        assert f'<option value="{region}"' in body


@pytest.mark.asyncio
async def test_tuya_settings_accept_every_supported_cloud_region(client, monkeypatch):
    current = {"language": "en", "timezone": "UTC"}
    saved = []
    monkeypatch.setattr(web_server, "load_settings", lambda: current.copy())
    monkeypatch.setattr(web_server, "save_settings", lambda value: saved.append(value))
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    for region in web_server.SUPPORTED_TUYA_CLOUD_REGIONS:
        response = await client.post(
            "/settings",
            data={
                "csrf_token": csrf_token,
                "action": "tuya",
                "tuya_access_id": "test-access-id",
                "tuya_access_secret": "test-access-secret",
                "tuya_region": region,
            },
            allow_redirects=False,
        )
        assert response.status == 302
        assert saved[-1]["tuya_region"] == region


@pytest.mark.asyncio
async def test_tuya_settings_reject_unknown_cloud_region(client, monkeypatch):
    saved = []
    monkeypatch.setattr(web_server, "save_settings", lambda value: saved.append(value))
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/settings",
        data={
            "csrf_token": csrf_token,
            "action": "tuya",
            "tuya_access_id": "test-access-id",
            "tuya_access_secret": "test-access-secret",
            "tuya_region": "invalid-region",
        },
        allow_redirects=False,
    )

    assert response.status == 400
    assert saved == []


@pytest.mark.asyncio
async def test_devices_page_offers_every_supported_tuya_protocol_version(client):
    response = await client.get("/devices")
    body = await response.text()

    assert response.status == 200
    assert 'name="tuya_protocol_version"' in body
    for version in web_server.SUPPORTED_TUYA_PROTOCOL_VERSIONS:
        assert f'<option value="{version}"' in body


@pytest.mark.asyncio
async def test_tuya_device_uses_selected_local_protocol_version(client, monkeypatch):
    class FakeCloud:
        def __init__(self, **_kwargs):
            pass

        def getdevices(self):
            return [{"id": "test-tuya-device", "name": "Test lamp", "key": "local-key"}]

    import tinytuya

    monkeypatch.setattr(tinytuya, "Cloud", FakeCloud)
    monkeypatch.setattr(web_server, "TUYA_ACCESS_ID", "test-access-id")
    monkeypatch.setattr(web_server, "TUYA_ACCESS_SECRET", "test-access-secret")
    device_manager = client.app["device_mgr"]
    device_manager.add_device.return_value = True
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/devices/add",
        data={
            "csrf_token": csrf_token,
            "provider": "tuya",
            "ip": "192.0.2.55",
            "tuya_device_id": "test-tuya-device",
            "tuya_protocol_version": "3.4",
        },
    )

    assert response.status == 200
    assert (await response.json())["ok"] is True
    assert device_manager.add_device.call_args.kwargs["config"] == {
        "device_id": "test-tuya-device",
        "local_key": "local-key",
        "version": 3.4,
    }


@pytest.mark.asyncio
async def test_tuya_device_is_rejected_when_cloud_returns_no_local_key(client, monkeypatch):
    class FakeCloud:
        def __init__(self, **_kwargs):
            pass

        def getdevices(self):
            return [{"id": "test-tuya-device", "name": "Test lamp", "key": ""}]

    import tinytuya

    monkeypatch.setattr(tinytuya, "Cloud", FakeCloud)
    monkeypatch.setattr(web_server, "TUYA_ACCESS_ID", "test-access-id")
    monkeypatch.setattr(web_server, "TUYA_ACCESS_SECRET", "test-access-secret")
    device_manager = client.app["device_mgr"]
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/devices/add",
        data={
            "csrf_token": csrf_token,
            "provider": "tuya",
            "ip": "192.0.2.55",
            "tuya_device_id": "test-tuya-device",
            "tuya_protocol_version": "3.4",
        },
    )

    assert response.status == 200
    assert (await response.json()) == {
        "ok": False,
        "error": "Tuya Cloud did not return a Local Key. "
        "Check the project services and app-account authorization.",
    }
    device_manager.add_device.assert_not_called()


@pytest.mark.asyncio
async def test_post_without_csrf_token_is_rejected(client):
    response = await client.post(
        "/settings",
        data={"action": "general", "language": "en", "timezone": "UTC"},
    )
    assert response.status == 403


@pytest.mark.asyncio
async def test_valid_settings_post_saves_only_submitted_values(client, monkeypatch):
    current = {
        "setup_complete": True,
        "telegram_mode": "disabled",
        "language": "en",
        "timezone": "UTC",
    }
    saved = []
    monkeypatch.setattr(web_server, "load_settings", lambda: current.copy())
    monkeypatch.setattr(web_server, "save_settings", lambda value: saved.append(value))
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/settings",
        data={
            "csrf_token": csrf_token,
            "action": "general",
            "language": "uk",
            "timezone": "Europe/Kyiv",
        },
        allow_redirects=False,
    )

    assert response.status == 302
    assert saved[0]["language"] == "uk"
    assert saved[0]["timezone"] == "Europe/Kyiv"
    assert saved[0]["telegram_mode"] == "disabled"


@pytest.mark.asyncio
async def test_language_change_refreshes_telegram_menu_and_future_messages():
    event_bus = EventBus()
    settings = ShowcaseSettings()
    subscriber_manager = ShowcaseSubscriberManager()
    telegram_app = MagicMock()
    telegram_app.bot.set_my_commands = AsyncMock()
    telegram_app.bot.send_message = AsyncMock()
    app = await web_server.start_web_server(
        event_bus,
        ShowcaseStateManager(event_bus),
        telegram_app=telegram_app,
        device_mgr=ShowcaseDeviceManager(event_bus),
        scenario_engine=ShowcaseScenarioEngine(),
        subscriber_mgr=subscriber_manager,
        telegram_mode="enabled",
        settings_loader=settings.load,
        settings_saver=settings.save,
        tcp_tester=lambda *_: "SHOWCASE",
        language="en",
        showcase_mode=True,
        start_site=False,
    )
    test_client = TestClient(TestServer(app))
    await test_client.start_server()
    try:
        csrf_token = aiohttp_jinja2.get_env(app).globals["csrf_token"]
        response = await test_client.post(
            "/settings",
            data={
                "csrf_token": csrf_token,
                "action": "general",
                "language": "de",
                "timezone": "Europe/Berlin",
            },
            allow_redirects=False,
        )
        approve_response = await test_client.post(
            "/admin",
            data={
                "csrf_token": csrf_token,
                "chat_id": "100200301",
                "action": "approve",
            },
            allow_redirects=False,
        )
    finally:
        await test_client.close()

    assert response.status == 302
    assert approve_response.status == 302
    commands = telegram_app.bot.set_my_commands.await_args.args[0]
    assert tuple(command.command for command in commands) == (
        "start",
        "stop",
        "battery",
        "help",
        "devices",
        "device_on",
        "device_off",
    )
    assert commands[0].description == "Aktuellen Status anzeigen"
    sent_message = telegram_app.bot.send_message.await_args.kwargs
    assert sent_message["text"].startswith("Ihre Anfrage wurde freigegeben")
    assert sent_message["reply_markup"].keyboard[0][0].text == "🔋 Batterie"


@pytest.mark.asyncio
async def test_device_states_endpoint_has_stable_object_shape(client):
    response = await client.get("/devices/states")
    assert response.status == 200
    assert await response.json() == {"devices": []}


def test_status_json_without_data_is_explicit():
    assert _build_status_json({"last_data": None}) == {"no_data": True}


def test_status_json_contains_inverter_measurements():
    result = _build_status_json(
        status_response(FakeInverterData(), FakeGridState(), FakeGeneratorState())
    )
    assert result["power_source"] == "Grid available"
    assert result["soc"] == 80
    assert result["soc_color"] == "#0f0"
    assert result["grid_voltage"] == "220V / 50.0Hz"
    assert result["house_power"] == 500
    assert result["total_pv_power"] == 300


@pytest.mark.parametrize(("soc", "color"), [(80, "#0f0"), (30, "#ff0"), (10, "#f44")])
def test_status_json_soc_colors(soc, color):
    result = _build_status_json(status_response(FakeInverterData(soc=soc)))
    assert result["soc_color"] == color


def test_status_json_reports_battery_and_generator_flow():
    data = FakeInverterData(
        power_source="no_grid",
        on_battery=True,
        battery_discharge=300,
        gen_voltage=220,
        gen_power=3000,
    )
    result = _build_status_json(
        status_response(data, FakeGridState(), FakeGeneratorState("gen_on"))
    )
    assert result["power_source"] == "Grid unavailable"
    assert result["power_source_color"] == "#f44"
    assert result["bat_flow"] == "↓ 300W"
    assert "running" in result["generator"]


@pytest.mark.asyncio
async def test_showcase_renders_populated_device_and_access_states(showcase_client):
    client, _, _, _ = showcase_client

    devices_response = await client.get("/devices")
    devices_body = await devices_response.text()
    access_response = await client.get("/admin")
    access_body = await access_response.text()

    assert devices_response.status == 200
    assert "UI showcase · Synthetic data only" in devices_body
    assert "Laundry plug" in devices_body
    assert "Garden lights" in devices_body
    assert "Workshop lamp" in devices_body
    assert "Consumption tracking" in devices_body
    assert access_response.status == 200
    assert "@maya_demo" in access_body
    assert "Waiting" in access_body
    assert "Approved" in access_body
    assert "Blocked" in access_body


@pytest.mark.asyncio
async def test_showcase_device_actions_change_only_in_memory(showcase_client):
    client, device_manager, _, _ = showcase_client
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/devices",
        data={
            "csrf_token": csrf_token,
            "device_id": "tuya-garden",
            "action": "turn_on",
        },
        headers={"Accept": "application/json"},
    )
    await asyncio.sleep(0.2)
    states = await (await client.get("/devices/states")).json()
    garden = next(item for item in states["devices"] if item["id"] == "tuya-garden")

    assert response.status == 200
    assert garden["online"] is True
    assert garden["on"] is True
    assert device_manager.load_events()[-1]["details"] == "Showcase interaction"


@pytest.mark.asyncio
async def test_showcase_access_action_updates_in_memory_allowlist(showcase_client):
    client, _, subscriber_manager, _ = showcase_client
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    response = await client.post(
        "/admin",
        data={"csrf_token": csrf_token, "chat_id": "100200301", "action": "approve"},
        allow_redirects=False,
    )

    assert response.status == 302
    assert 100200301 in subscriber_manager.subscribers
    assert all(item["chat_id"] != 100200301 for item in subscriber_manager.pending)


@pytest.mark.asyncio
async def test_showcase_add_device_and_settings_never_use_real_backends(showcase_client):
    client, device_manager, _, settings = showcase_client
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]

    add_response = await client.post(
        "/devices/add",
        data={
            "csrf_token": csrf_token,
            "provider": "tapo",
            "ip": "192.0.2.99",
            "tapo_name": "Reading nook",
        },
        headers={"Accept": "application/json"},
    )
    settings_response = await client.post(
        "/settings",
        data={
            "csrf_token": csrf_token,
            "action": "general",
            "language": "de",
            "timezone": "Europe/Berlin",
        },
        allow_redirects=False,
    )

    assert await add_response.json() == {
        "ok": True,
        "name": "Reading nook",
        "scenarios": 0,
    }
    assert device_manager.get_device("tapo-new-1").name == "Reading nook"
    assert settings_response.status == 302
    assert settings.values["language"] == "de"
    assert settings.values["timezone"] == "Europe/Berlin"


@pytest.mark.asyncio
async def test_forecast_settings_render_and_save(client, monkeypatch):
    from inverterscout.settings import forecast

    forecast._store().delete(forecast.RECORD)
    saved_app_settings = []
    monkeypatch.setattr(web_server, "save_settings", lambda value: saved_app_settings.append(value))
    try:
        body = await (await client.get("/settings")).text()
        assert 'name="floor_soc"' in body
        assert 'name="house_rate_pct_h"' in body

        csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]
        response = await client.post(
            "/settings",
            data={
                "csrf_token": csrf_token,
                "action": "forecast",
                "floor_soc": "13",
                "house_rate_pct_h": "5.66",
                "alert_low_soc": "30",
                "alert_critical_soc": "15",
            },
            allow_redirects=False,
        )
        assert response.status == 302
        params = forecast.load_params()
        assert params["floor_soc"] == 13
        assert params["house_rate_pct_h"] == pytest.approx(5.66)
        assert saved_app_settings == []  # the main settings record is not rewritten

        body = await (await client.get("/settings")).text()
        assert 'value="13"' in body
        assert 'value="5.66"' in body
    finally:
        forecast._store().delete(forecast.RECORD)


@pytest.mark.asyncio
async def test_forecast_settings_reject_invalid_values(client):
    from inverterscout.settings import forecast

    forecast._store().delete(forecast.RECORD)
    csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]
    try:
        for bad in (
            {"floor_soc": "80"},
            {"house_rate_pct_h": "abc"},
            {"alert_low_soc": "15", "alert_critical_soc": "30"},
        ):
            data = {
                "csrf_token": csrf_token,
                "action": "forecast",
                "floor_soc": "13",
                "house_rate_pct_h": "",
                "alert_low_soc": "30",
                "alert_critical_soc": "15",
                **bad,
            }
            response = await client.post("/settings", data=data, allow_redirects=False)
            assert response.status == 400, bad
        assert forecast.load_params() == forecast.DEFAULTS
    finally:
        forecast._store().delete(forecast.RECORD)


@pytest.mark.asyncio
async def test_extension_page_is_served_with_nav_link_and_css(monkeypatch):
    from inverterscout import extensions

    page = extensions.WebPageSpec(
        slug="demo",
        label=lambda lang: "Demo page",
        render=lambda lang: '<section class="panel"><h1>Hello</h1></section>',
        icon="clock",
        css=".demo{color:red}",
    )
    broken = extensions.WebPageSpec(
        slug="broken", label=lambda lang: "Broken", render=lambda lang: 1 / 0
    )
    monkeypatch.setattr(extensions, "web_pages", lambda: [page, broken])

    event_bus = MagicMock()
    event_bus.request = AsyncMock(
        return_value=status_response(FakeInverterData(), FakeGridState(), FakeGeneratorState())
    )
    device_manager = MagicMock()
    device_manager.devices = {}
    device_manager.list_devices.return_value = []
    device_manager.get_log.return_value = []
    monkeypatch.setattr(web_server, "_test_tcp_connect", lambda *args: "OK")
    app = await web_server.start_web_server(
        event_bus,
        MagicMock(),
        telegram_app=None,
        device_mgr=device_manager,
        scenario_engine=MagicMock(),
        start_site=False,
    )
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        response = await client.get("/ext/demo")
        body = await response.text()
        assert response.status == 200
        assert "<h1>Hello</h1>" in body
        assert 'href="/ext/demo.css"' in body
        assert 'aria-current="page"' in body

        css = await client.get("/ext/demo.css")
        assert css.status == 200
        assert css.content_type == "text/css"
        assert ".demo{color:red}" in await css.text()

        home = await (await client.get("/")).text()
        assert 'href="/ext/demo"' in home and "Demo page" in home

        failed = await client.get("/ext/broken")
        assert failed.status == 200  # a broken extension never breaks the UI
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_admin_feature_column_absent_without_extensions(client):
    body = await (await client.get("/admin")).text()
    assert "feature-open" not in body
    assert "breaker" not in body


@pytest.mark.asyncio
async def test_admin_feature_switches(monkeypatch):
    from inverterscout import extensions
    from inverterscout.settings import user_features as store

    store._store().delete(store.RECORD)
    monkeypatch.setattr(
        extensions,
        "user_features",
        lambda: [extensions.FeatureSpec("demo.alerts", lambda lang: "Schedule news")],
    )
    subscribers = ShowcaseSubscriberManager()
    event_bus = MagicMock()
    event_bus.request = AsyncMock(
        return_value=status_response(FakeInverterData(), FakeGridState(), FakeGeneratorState())
    )
    device_manager = MagicMock()
    device_manager.devices = {}
    device_manager.list_devices.return_value = []
    device_manager.get_log.return_value = []
    monkeypatch.setattr(web_server, "_test_tcp_connect", lambda *args: "OK")
    state_manager = MagicMock()
    state_manager.grid = FakeGridState()
    app = await web_server.start_web_server(
        event_bus,
        state_manager,
        telegram_app=None,
        device_mgr=device_manager,
        scenario_engine=MagicMock(),
        start_site=False,
        subscriber_mgr=subscribers,
    )
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        active = sorted(subscribers.subscribers)
        assert active, "showcase has approved users"
        chat_id = active[0]
        checked = 'name="feature" value="demo.alerts" checked'
        body = await (await client.get("/admin")).text()
        assert body.count(checked) == len(active)  # on by default
        assert body.count('class="secondary feature-open"') == len(active)
        assert body.count("popover>") == len(active)  # one breaker panel per user
        assert "Schedule news" in body
        assert "1 of 1" in body
        heads = body.split("<thead>")
        assert "Features" not in heads[1] and "Features" in heads[2]  # active table only

        csrf_token = aiohttp_jinja2.get_env(client.app).globals["csrf_token"]
        form = {"csrf_token": csrf_token, "action": "features", "chat_id": str(chat_id)}
        response = await client.post("/admin", data=form, allow_redirects=False)  # all off
        assert response.status == 302
        assert store.is_enabled(chat_id, "demo.alerts") is False
        body = await (await client.get("/admin")).text()
        assert body.count(checked) == len(active) - 1
        assert "0 of 1" in body

        on = {**form, "feature": "demo.alerts"}
        assert (await client.post("/admin", data=on, allow_redirects=False)).status == 302
        assert store.is_enabled(chat_id, "demo.alerts") is True

        bad = await client.post("/admin", data={**form, "feature": "nope.x"}, allow_redirects=False)
        assert bad.status == 400
        stranger = await client.post(
            "/admin", data={**on, "chat_id": "999999999"}, allow_redirects=False
        )
        assert stranger.status == 400
    finally:
        await client.close()
        store._store().delete(store.RECORD)
