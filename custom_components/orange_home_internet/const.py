"""Constants for Orange Belgium Home Internet."""

from datetime import timedelta

DOMAIN = "orange_home_internet"

UPDATE_INTERVAL = timedelta(hours=1)
# Used after bot protection refused a request, so the integration does not insist.
BLOCKED_INTERVAL = timedelta(hours=12)

# An Orange login lasts about an hour, so logins are spread over the day. In
# between, the sensors keep their last values. The user chooses the hours between
# logins. The minimum keeps the number of logins per day low.
CONF_LOGIN_INTERVAL = "login_interval"
DEFAULT_LOGIN_INTERVAL = 6
MIN_LOGIN_INTERVAL = 2
MAX_LOGIN_INTERVAL = 24
# The hourly check can come a few seconds early, which would cost another hour.
LOGIN_TOLERANCE = timedelta(minutes=5)
# Logins started with the button count separately, on top of the automatic ones.
MAX_BUTTON_LOGINS = 4
LOGIN_WINDOW = timedelta(hours=24)

# Orange returns no limit. Peak hours have one of 3 TB, off-peak hours have none.
CONF_PEAK_LIMIT = "peak_limit"
DEFAULT_PEAK_LIMIT = 3000
# Peak time runs from this hour until midnight, Belgian time, every day.
PEAK_START_HOUR = 17

# Orange returns no speed, only plan codes. These are the speeds (down, up, in
# Mbit/s), region and connection type that the customer zone shows per plan.
OFFERS: dict[str, tuple[int, int, str | None, str]] = {
    # An offer that comes without a plan code. The customer zone showed 500 and 50.
    "CO000501": (500, 50, "north", "cable"),
    "AO006205": (150, 15, "north", "cable"),
    "AO006206": (200, 10, "south", "cable"),
    "AO005006": (500, 50, "north", "cable"),
    "AO005017": (400, 20, "south", "cable"),
    "AO006171": (1000, 50, "north", "cable"),
    "AO006172": (1000, 20, "south", "cable"),
    "AO006347": (500, 500, None, "fiber"),
    "AO006348": (1000, 1000, None, "fiber"),
    "AO006349": (2500, 1200, None, "fiber"),
}
