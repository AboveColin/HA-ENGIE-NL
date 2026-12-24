"""Constants for the ENGIE Energie NL integration."""

from __future__ import annotations

DOMAIN = "engie_nl"
MANUFACTURER = "ENGIE Nederland Retail B.V."

CONF_TOKENS = "tokens"
CONF_CUSTOMER_ID = "customer_id"
CONF_INCLUDE_DAY_AHEAD = "include_day_ahead"
CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"

# ENGIE receives P4 (smart meter) data once a day and the app shows yesterday
# at the earliest. Polling more often than hourly finds nothing new; the
# minimum exists so a misconfigured entry cannot hammer the gateway.
DEFAULT_SCAN_INTERVAL_MINUTES = 60
MIN_SCAN_INTERVAL_MINUTES = 15

# Window sizes for the per-poll reads. Two weeks of consumption covers the
# P4 lag with room; 60 days of readings always contains the latest one.
CONSUMPTION_DAYS = 14
# Hourly smart-meter data. Each poll asks for the current month and at least a
# week, so late hours at the start of a month are still filled in.
HOURLY_USAGE_DAYS = 7
# The history for new statistics. The app also asks for up to six months.
USAGE_HISTORY_DAYS = 180
READINGS_DAYS = 60

# How far ahead /api/v1/tariffs is asked. Both dates are required (the gateway
# answers 422 and names them otherwise), and a tariff entry carries its own
# date_start and date_end, so a month forward covers a contract that changes
# mid-period. The window starts at the first day of usage that is polled, so
# that the cost of those hours can be calculated.
TARIFF_WINDOW_DAYS = 31

# Values of MeteringPoint.kind seen or expected. The app's model stores it as
# a free string; the live fixture decides which spelling is real.
ELECTRICITY_KINDS = {"e", "elk", "electricity", "elektriciteit", "stroom", "power"}
GAS_KINDS = {"g", "gas"}
