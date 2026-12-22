"""Measured Delta M-series device facts, and the polling strategy built on them."""

from typing import Final

from .protocol import EVENT_LOG_READS, FIRMWARE_READS

ADVERT_GAP_MAX_SECONDS: Final = 2  # longest gap between adverts while nothing was connected, rounded up

DOMAIN: Final = "delta_m_series"
CONF_KEY: Final = "key"  # discovery key: model prefix and the advertised 4-digit suffix
CONF_MODEL: Final = "model"
CONF_PAUSED: Final = "paused"  # an entry option, because options are known before the first connect after a restart
POLL_INTERVAL_SECONDS: Final = (
    30  # held polls were answered every time at 30 s; a failed poll drops the link, so the next one reconnects
)
REQUEST_TIMEOUT_SECONDS: Final = 5  # write plus reply; a clean PC request took up to 4.5 s, proxy reads averaged at most 0.2 s
READ_BUDGET_SECONDS: Final = 25  # one poll's reads (up to 15); two slow replies fit, and it ends before the next poll
FIRMWARE_RETRY_SECONDS: Final = 3600  # after a failed firmware read, wait this long before asking again
ADVERT_WAIT_SECONDS: Final = 5  # how long a poll waits for an advert before it gives up without connecting
CONNECT_ATTEMPTS: Final = 2  # establish_connection tries; one retry covers a dropped first connect
CONNECT_BUDGET_SECONDS: Final = 50  # two 20 s library tries, backoff, notify and the serial read; slowest proxy connect 1.4 s
CLIENT_IDLE_DISCONNECT_SECONDS: Final = 40  # held across 30 s polls; shorter than the 45 s idle gap that survived at night
SLOW_POLL_SECONDS: Final = 300  # once AC power stops answering, which frees the link for the app
NIGHT_POLL_SECONDS: Final = 1800  # the same with the sun down; today's midnight reset then shows within an hour
UNREACHABLE_SECONDS: Final = 2 * 3600  # about four night polls; leaves most of the curve's 16 hours to fix the link
NAK_BACKOFF_COUNT: Final = 3  # one daylight poll NAKed on its own, so a single NAK is not night

FIRMWARE_KEYS: Final = tuple(read.key for read in FIRMWARE_READS)
EVENT_LOG_KEYS: Final = tuple(read.key for read in EVENT_LOG_READS)  # ten entries each, newest first
ZIGBEE_KEYS: Final = ("zigbee_status", "zigbee_signal", "zigbee_pan_id")  # the link to the Tesla gateway
ZIGBEE_SECONDS: Final = 300  # how often the ZigBee link is read, also after a first failure
EXTRA_RETRY_SECONDS: Final = 3600  # after two failed reads of one optional group in a row; each drops the link
RAW_KEYS: Final = ("raw_0133", "raw_732e", "raw_7802", "raw_7902", "raw_7903", "raw_c557", "raw_c559", "raw_7b01")
EVENT_LOG_SECONDS: Final = 3600  # how often the event log is read; new entries are rare
EVENT_LOG_RETRY_SECONDS: Final = 300  # after a first failed event log read, so one dropped link does not hide it for an hour
FIRMWARE_PLACEHOLDER: Final = "1.1.0"  # power and safety answer this while the inverter wakes up
FIRMWARE_PLACEHOLDER_POLLS: Final = 3  # polls with AC power answering before a repeated 1.1.0 counts as the real version

# The list M Professional 1.4.57 reads for its update check, without a login (captured 2026-12-22). Never fetch a file from it.
FIRMWARE_LIST_URL: Final = "http://testiot.vidagrid.com/upload/list/"
FIRMWARE_LIST_TIMEOUT_SECONDS: Final = 10
FIRMWARE_LIST_MAX_BYTES: Final = 64 * 1024  # the captured list was 924 bytes; it comes unencrypted, so a reply could be anything

# Read in this order after the serial read.
POLL_KEYS: Final = ("lifetime_energy", "today_energy", "ac_power", "ac_voltage", "ac_current", "ac_frequency")
PV_KEYS: Final = ("pv1_voltage", "pv1_current", "pv2_voltage", "pv2_current")
PV3_KEYS: Final = ("pv3_voltage", "pv3_current")  # an M4 has no third string and answers these with noise
CODE_KEYS: Final = ("status_code", "error_code")
# Set up from Delta's model list, not yet confirmed by an owner; each asks for a report.
UNTESTED_MODELS: Final = ("M5-TL-US", "M6-TL-US", "M10-TL-US", "M10-4-TL-US")
_TWO_TRACKERS: Final = (*POLL_KEYS, *PV_KEYS, "pv_power", *CODE_KEYS)
_THREE_TRACKERS: Final = (*POLL_KEYS, *PV_KEYS, *PV3_KEYS, "pv_power", *CODE_KEYS)
# Tracker counts from Delta's M-series datasheet (rev 16.1); no PV4 read was ever captured, so the M10-4 shows three of four.
MODEL_KEYS: Final = {  # per model, in read order
    "M4-TL-US": _TWO_TRACKERS,
    "M5-TL-US": _TWO_TRACKERS,
    "M6-TL-US": _THREE_TRACKERS,
    "M8-TL-US": _THREE_TRACKERS,
    "M10-TL-US": _TWO_TRACKERS,
    "M10-4-TL-US": _THREE_TRACKERS,
}

# Lifetime energy bounds, keyed on the advertised model; untested models assume the number in the name is kW.
RATED_WATTS: Final = {
    "M4-TL-US": 4000,
    "M8-TL-US": 8000,
    "M5-TL-US": 5000,
    "M6-TL-US": 6000,
    "M10-TL-US": 10000,
    "M10-4-TL-US": 10000,
}
LIFETIME_RATE_MARGIN: Final = 1.25  # headroom over rated power for clock and rating error
LIFETIME_SLACK_WH: Final = 100  # absorbs poll jitter when two reads are close together
RESTART_RISE_HOURS: Final = 30 * 24  # most rated-power hours a first reading after a restart may rise above the stored one
RESTART_CONFIRM_READS: Final = 10  # agreeing, rising readings that override that limit; about 5 minutes at the 30 s poll

# Filling an outage from the stored power curve.
GAP_MIN_SECONDS: Final = 600  # two 5-minute samples; a shorter outage is not worth filling
GAP_MIN_WH: Final = 50  # less is the first light between two slow polls, not an outage
GAP_SETTLE_SECONDS: Final = 120  # Home Assistant writes its own rows 10 s after the hour; never race it
CURVE_RETRY_SECONDS: Final = 300  # after a curve read without data, or a first failed one
FILL_ATTEMPTS: Final = 3  # each try reads the whole curve again; a locked database is usually free within minutes
CURVE_ERROR_SHARE: Final = 0.15  # curve against counter; whole days differed by at most 3%, single hours by up to 22%
CURVE_ERROR_WH: Final = 300  # on top, for the samples at both ends of a short gap
