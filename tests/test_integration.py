"""Tests inside Home Assistant."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import re

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, STATE_UNAVAILABLE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.orange_home_internet.const import (
    DOMAIN,
    MAX_BUTTON_LOGINS,
)
from custom_components.orange_home_internet.coordinator import (
    LoginLimiter,
    LoginLimitError,
)
from custom_components.orange_home_internet.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .fake_orange import CUSTOMER_ID, LINE_ID, MSISDN, PASSWORD, USERNAME

# With the default of 6 hours between logins.
MAX_LOGINS = 4
LOGIN = "POST sso.orange.be/auth/sm/login.fcc"
LOGIN_PAGE = "GET www.orange.be/nl/e-services/login"
USED = "sensor.orange_home_internet_data_used"
CREDENTIALS = {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD}


async def _setup(hass, entry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _later(hass, freezer, delay: timedelta) -> None:
    freezer.tick(delay)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_sensors(hass, entry, freezer) -> None:
    """All sensors have the right value and unit."""
    freezer.move_to("2026-12-09 23:10:00+01:00")
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    expected = {
        "data_used": ("551.25", "GB"),
        "data_used_peak": ("273.09", "GB"),
        "data_used_off_peak": ("278.15", "GB"),
        "period_start": ("2026-11-24T23:00:00+00:00", None),
        "period_end": ("2026-12-24T22:59:59+00:00", None),
        "last_updated_by_orange": ("2026-12-23T16:30:52+00:00", None),
        "monthly_price": ("62.0", "EUR"),
        "plan": ("Livebox Up", None),
        "maximum_download_speed": ("500", "Mbit/s"),
        "maximum_upload_speed": ("50", "Mbit/s"),
        "region": ("north", None),
        "connection_type": ("cable", None),
        "modem": ("Modem 3", None),
        "peak_limit_used": ("9.103", "%"),
        "period_progress": ("50.0", "%"),
        "peak_allowance_so_far": ("1500.0", "GB"),
        "peak_difference_from_allowance": ("-1226.91", "GB"),
        "peak_pace": ("within", None),
        "peak_data_left": ("2726.91", "GB"),
        "days_left_in_period": ("15", "d"),
    }
    states = {
        state.entity_id.removeprefix("sensor.orange_home_internet_"): (
            state.state,
            state.attributes.get("unit_of_measurement"),
        )
        for state in hass.states.async_all("sensor")
    }
    assert states == expected
    registry = er.async_get(hass)
    disabled = [
        item.unique_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.disabled
    ]
    assert sorted(disabled) == [
        f"{LINE_ID}_customer_number",
        f"{LINE_ID}_easy_switch_id",
        f"{LINE_ID}_fcl_id",
    ]
    assert hass.states.get(USED).attributes["last_reset"].startswith("2026-11-25")


async def test_other_limit(hass, entry, fake, freezer) -> None:
    """A new limit shows at once, without another login."""
    freezer.move_to("2026-12-09 23:10:00+01:00")
    await _setup(hass, entry)
    calls = fake.calls.total()
    limit = "number.orange_home_internet_peak_limit"
    assert hass.states.get(limit).state == "3000"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": limit, "value": 500}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(limit).state) == 500
    prefix = "sensor.orange_home_internet_peak_"
    assert hass.states.get(f"{prefix}allowance_so_far").state == "250.0"
    assert hass.states.get(f"{prefix}pace").state == "ahead"
    assert fake.calls.total() == calls
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get(limit).state) == 500


async def test_allowance_grows_every_peak_hour(hass, entry, fake, freezer) -> None:
    """The allowance follows the clock without asking Orange anything."""
    freezer.move_to("2026-12-09 16:59:50+01:00")
    await _setup(hass, entry)
    allowance = "sensor.orange_home_internet_peak_allowance_so_far"
    assert float(hass.states.get(allowance).state) == 1400
    calls = fake.calls.total()
    await _later(hass, freezer, timedelta(seconds=11))
    assert float(hass.states.get(allowance).state) == pytest.approx(1400 + 100 / 7)
    assert fake.calls.total() == calls


async def test_peak_time_follows_the_clock(hass, entry, freezer) -> None:
    """The sensor changes at 17:00 and at midnight, without waiting for Orange."""
    freezer.move_to("2026-12-09 16:50:00+01:00")
    await _setup(hass, entry)
    peak = "binary_sensor.orange_home_internet_peak_time_now"
    assert hass.states.get(peak).state == "off"
    await _later(hass, freezer, timedelta(minutes=10, seconds=1))
    assert hass.states.get(peak).state == "on"
    await _later(hass, freezer, timedelta(hours=7))
    assert hass.states.get(peak).state == "off"


@pytest.mark.parametrize("language", ["en", "nl"])
async def test_dashboard_card(hass, entry, language) -> None:
    """Every entity on the card exists."""
    hass.config.language = language
    await _setup(hass, entry)
    folder = Path(__file__).parent.parent / "dashboards"
    card = (folder / f"card-{language}.yaml").read_text()
    entities = re.findall(r"entity: (\S+)", card)
    assert len(entities) > 8
    assert [item for item in entities if hass.states.get(item) is None] == []


async def test_unknown_offer(hass, entry, fake) -> None:
    """A plan without known speeds shows unknown, not a guess."""
    fake.status["api.orange.be/api/bff/b2c-selfcare/v1/getModemVersion"] = 500
    fake.subscriptions[1]["bOffer"] = []
    fake.subscriptions[1]["offerId"] = "CO999999"
    await _setup(hass, entry)
    speed = hass.states.get("sensor.orange_home_internet_maximum_download_speed")
    assert speed.state == "unknown"
    assert hass.states.get(USED).state == "551.25"


async def test_offer_without_plan_code(hass, entry, fake) -> None:
    """The offer itself is enough when its speed is known."""
    fake.subscriptions[1]["bOffer"] = []
    await _setup(hass, entry)
    speed = hass.states.get("sensor.orange_home_internet_maximum_download_speed")
    assert speed.state == "500"


async def test_hourly_update(hass, entry, fake, freezer) -> None:
    """Updates follow Orange and recover after a problem."""
    await _setup(hass, entry)
    usage = "api.orange.be/api/obe/customer-usage/v1/usage"
    fake.status[usage] = 503
    await _later(hass, freezer, timedelta(minutes=61))
    assert hass.states.get(USED).state == "551.25"
    assert not entry.runtime_data.last_update_success
    fake.status.clear()
    fake.usage["Usage"] = 560.5
    await _later(hass, freezer, timedelta(minutes=61))
    assert hass.states.get(USED).state == "560.5"


async def test_refused_password_stops_logins(hass, entry, fake, freezer) -> None:
    """After a refusal Home Assistant asks for a password and stops trying."""
    await _setup(hass, entry)
    fake.password = "changed"
    fake.session_valid = False
    fake.reject_tokens = True
    for _ in range(20):
        await _later(hass, freezer, timedelta(minutes=61))
    assert fake.calls[LOGIN] == 2
    flows = hass.config_entries.flow.async_progress()
    assert [flow["step_id"] for flow in flows] == ["reauth_confirm"]

    fake.reject_tokens = False
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: PASSWORD}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "changed"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data == {CONF_USERNAME: USERNAME, CONF_PASSWORD: "changed"}
    assert hass.states.get(USED).state == "551.25"


async def test_expired_login_waits_for_the_next_planned_one(
    hass, entry, fake, freezer
) -> None:
    """With logins of under an hour, there are 4 per day and no gaps in the data."""
    fake.token_seconds = 1800
    await _setup(hass, entry)
    fake.usage["Usage"] = 560.5
    states = []
    for _ in range(72):
        fake.session_valid = False
        fake.tokens.clear()
        await _later(hass, freezer, timedelta(minutes=61))
        states.append(hass.states.get(USED).state)
    assert states[:5] == ["551.25"] * 5
    assert set(states[5:]) == {"560.5"}
    assert 11 <= fake.calls[LOGIN] <= 13


async def test_login_limit(hass, freezer) -> None:
    """The limit holds after a restart and ends after a day."""
    for _ in range(MAX_LOGINS + MAX_BUTTON_LOGINS):
        limiter = LoginLimiter(hass, "x")
        await limiter.async_check()
        await limiter.async_count()
    with pytest.raises(LoginLimitError):
        await LoginLimiter(hass, "x").async_check()
    freezer.tick(timedelta(hours=24, minutes=1))
    await LoginLimiter(hass, "x").async_check()


async def _reload(hass, entry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_restarts_keep_the_data_without_a_login(
    hass, entry, fake, freezer
) -> None:
    """Reloading again and again shows the same values and costs no login."""
    await _setup(hass, entry)
    before = {state.entity_id: state.state for state in hass.states.async_all()}
    for _ in range(MAX_LOGINS + 2):
        await _reload(hass, entry)
    after = {state.entity_id: state.state for state in hass.states.async_all()}
    assert after == before
    assert fake.calls[LOGIN] == 1
    fake.usage["Usage"] = 560.5
    freezer.tick(timedelta(hours=7))
    await _reload(hass, entry)
    assert hass.states.get(USED).state == "560.5"
    assert fake.calls[LOGIN] == 2


@pytest.mark.parametrize(
    "problem",
    [
        {"block": "orange.be"},
        {"password": "changed"},
        {"status": {"sso.orange.be/auth/sm/login.fcc": 503}},
        {"usage": {}},
    ],
)
async def test_failed_update_keeps_the_values(
    hass, entry, fake, freezer, problem
) -> None:
    """No failure makes an entity unavailable, also not after a restart."""

    def states() -> dict[str, str]:
        return {
            item: hass.states.get(item).state
            for item in (USED, f"{USED}_peak", "sensor.orange_home_internet_plan")
        }

    await _setup(hass, entry)
    before = states()
    for name, value in problem.items():
        setattr(fake, name, value)
    _expire(fake)
    await _later(hass, freezer, timedelta(hours=7))
    assert not entry.runtime_data.last_update_success
    assert states() == before
    await _reload(hass, entry)
    assert states() == before
    # A restart at the moment that a login is due, which then fails.
    freezer.tick(timedelta(hours=13))
    logins = fake.calls.total()
    await _reload(hass, entry)
    assert fake.calls.total() > logins
    assert entry.state is ConfigEntryState.LOADED
    assert not entry.runtime_data.last_update_success
    assert states() == before
    assert STATE_UNAVAILABLE not in {item.state for item in hass.states.async_all()}


async def test_restarts_without_data_do_not_exceed_the_limit(hass, entry, fake) -> None:
    """While there is nothing to show, all logins may be used, but no more."""
    fake.usage = {}
    await _setup(hass, entry)
    for _ in range(MAX_LOGINS + MAX_BUTTON_LOGINS + 2):
        await _reload(hass, entry)
    assert fake.calls[LOGIN] == MAX_LOGINS + MAX_BUTTON_LOGINS
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_first_start_of_this_version_after_a_day_of_restarts(
    hass, entry, fake
) -> None:
    """Version 0.1.4 kept no data, and may have used every automatic login."""
    limiter = LoginLimiter(hass, entry.entry_id)
    for _ in range(MAX_LOGINS):
        await limiter.async_count()
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(USED).state == "551.25"
    _expire(fake)
    await _press(hass)
    assert await entry.runtime_data.limiter.async_recent_logins() == (4, 2)


async def test_reaching_the_limit_is_logged_once(
    hass, entry, fake, freezer, caplog
) -> None:
    """The log says at the normal level why the values are old."""
    await _setup(hass, entry)
    for _ in range(MAX_LOGINS - 1):
        await entry.runtime_data.limiter.async_count()
    _expire(fake)
    for _ in range(4):
        await _later(hass, freezer, timedelta(hours=2))
    warnings = [
        item.message
        for item in caplog.records
        if item.levelname == "WARNING" and "Keeping the last values" in item.message
    ]
    assert len(warnings) == 1
    assert "4 automatic logins in 24 hours" in warnings[0]


async def _press(hass) -> None:
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.orange_home_internet_update_now"},
        blocking=True,
    )
    await hass.async_block_till_done()


def _expire(fake) -> None:
    """End the login at Orange."""
    fake.session_valid = False
    fake.tokens.clear()


async def test_button_with_a_working_login(hass, entry, fake) -> None:
    """The button updates without logging in again."""
    await _setup(hass, entry)
    fake.usage["Usage"] = 560.5
    for _ in range(MAX_BUTTON_LOGINS + 2):
        await _press(hass)
    assert hass.states.get(USED).state == "560.5"
    assert fake.calls[LOGIN] == 1


async def test_button_logs_in_when_automatic_logins_are_used_up(
    hass, entry, fake, freezer
) -> None:
    """The button has logins of its own, and the next automatic one waits for it."""
    limiter = LoginLimiter(hass, entry.entry_id)
    for _ in range(MAX_LOGINS - 1):
        await limiter.async_count()
    await _setup(hass, entry)
    _expire(fake)
    fake.usage["Usage"] = 560.5
    await _later(hass, freezer, timedelta(hours=7))
    assert hass.states.get(USED).state == "551.25"
    await _press(hass)
    assert hass.states.get(USED).state == "560.5"
    assert fake.calls[LOGIN] == 2
    # All four automatic logins are a day old now, the one of the button is not.
    await _later(hass, freezer, timedelta(hours=5))
    await _press(hass)
    assert await entry.runtime_data.limiter.async_recent_logins() == (4, 1)


async def test_button_limit(hass, entry, fake, freezer) -> None:
    """Pressing again and again cannot cause more logins, and says why."""
    await _setup(hass, entry)
    for _ in range(MAX_BUTTON_LOGINS):
        _expire(fake)
        await _press(hass)
    _expire(fake)
    for _ in range(3):
        with pytest.raises(HomeAssistantError) as error:
            await _press(hass)
        assert error.value.translation_key == "login_limit"
    assert fake.calls[LOGIN] == 1 + MAX_BUTTON_LOGINS
    # The last values stay, and automatic logins go on 6 hours after the last login.
    assert hass.states.get(USED).state == "551.25"
    await _later(hass, freezer, timedelta(hours=5))
    assert fake.calls[LOGIN] == 1 + MAX_BUTTON_LOGINS
    await _later(hass, freezer, timedelta(hours=2))
    assert fake.calls[LOGIN] == 2 + MAX_BUTTON_LOGINS


async def test_button_respects_bot_protection(hass, entry, fake) -> None:
    """After a refusal the button sends nothing, also when a login still works."""
    await _setup(hass, entry)
    fake.block = "orange.be"
    with pytest.raises(HomeAssistantError) as error:
        await _press(hass)
    assert error.value.translation_key == "update_failed"
    fake.block = None
    calls = fake.calls.total()
    with pytest.raises(HomeAssistantError) as error:
        await _press(hass)
    assert error.value.translation_key == "blocked"
    assert fake.calls.total() == calls


async def test_button_after_a_refused_password(hass, entry, fake) -> None:
    """The button does not try a refused password again."""
    await _setup(hass, entry)
    fake.password = "changed"
    _expire(fake)
    for _ in range(3):
        with pytest.raises(HomeAssistantError):
            await _press(hass)
    assert fake.calls[LOGIN] == 2


@pytest.mark.parametrize(("hours", "logins"), [(2, 12), (5, 5), (6, 4), (24, 1)])
async def test_time_between_updates(hass, entry, fake, freezer, hours, logins) -> None:
    """The user chooses the time between logins, and the maximum follows."""
    await _setup(hass, entry)
    setting = "number.orange_home_internet_time_between_updates"
    assert hass.states.get(setting).state == "6"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": setting, "value": hours}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(setting).state) == hours
    assert fake.calls[LOGIN] == 1
    for _ in range(72):
        _expire(fake)
        # The check comes a little early compared with the last login.
        await _later(hass, freezer, timedelta(minutes=59, seconds=59))
        await _later(hass, freezer, timedelta(seconds=1))
    assert fake.calls[LOGIN] == pytest.approx(1 + 3 * logins, abs=2)


async def test_block_at_start(hass, entry, fake, freezer) -> None:
    """After bot protection there are no requests for 12 hours."""
    fake.block = "orange.be"
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    for _ in range(5):
        await _later(hass, freezer, timedelta(hours=2))
    assert fake.calls.total() == 1
    fake.block = None
    await _later(hass, freezer, timedelta(hours=3))
    assert entry.state is ConfigEntryState.LOADED


async def test_block_while_running(hass, entry, fake, freezer) -> None:
    """A running integration also waits 12 hours."""
    await _setup(hass, entry)
    fake.block = "orange.be"
    await _later(hass, freezer, timedelta(minutes=61))
    calls = fake.calls.total()
    for _ in range(5):
        await _later(hass, freezer, timedelta(hours=2))
    assert fake.calls.total() == calls
    assert hass.states.get(USED).state == "551.25"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"password": "other"}, "invalid_auth"),
        ({"block": "login"}, "blocked"),
        ({"status": {"sso.orange.be/auth/sm/login.fcc": 502}}, "cannot_connect"),
        ({"subscriptions": []}, "no_internet"),
        ({"usage": {}}, "unexpected_answer"),
    ],
)
async def test_setup_screen(hass, new_session, fake, change, error) -> None:
    """Each problem has its own message, and a second try can succeed."""
    good = {name: getattr(fake, name) for name in change}
    for name, value in change.items():
        setattr(fake, name, value)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["errors"] == {"base": error}
    for name, value in good.items():
        setattr(fake, name, value)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == CREDENTIALS
    assert USERNAME not in result["title"]
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_same_connection_twice(hass, entry) -> None:
    """One connection can be added once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=CREDENTIALS
    )
    assert result["reason"] == "already_configured"


async def test_diagnostics_are_safe(hass, entry, fake) -> None:
    """The file can be shared."""
    await _setup(hass, entry)
    result = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert '"used": 551.25' in result
    assert '"logins_last_24_hours": 1' in result
    assert '"offerId": "str"' in result
    assert '"AO005006": "bOffer[].priceAlterationData[].id"' in result
    for private in (USERNAME, PASSWORD, CUSTOMER_ID, LINE_ID, MSISDN, *fake.tokens):
        assert private not in result


async def test_remove(hass, entry, hass_storage) -> None:
    """Removing the account leaves nothing behind."""
    await _setup(hass, entry)
    key = f"{DOMAIN}.{entry.entry_id}.logins"
    data_key = f"{DOMAIN}.{entry.entry_id}.data"
    assert key in hass_storage
    assert data_key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
    assert data_key not in hass_storage
