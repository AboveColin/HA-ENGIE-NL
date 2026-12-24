"""The rates of a contract, added up from the parts that ENGIE sends.

``GET /api/v1/tariffs`` has one entry per part of a price, such as the supply
rate, the energy tax and the grid operator's charge, each with its own period.
What a customer pays is the sum of the parts that apply today. The rules are
those of the ENGIE app's own cost calculator. On 2026-12-24 the sums matched the
totals in the customer record of a live account, for electricity and for gas.
"""

from __future__ import annotations

from calendar import isleap
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from engie_nl.generated import MGWTariff

# What ENGIE pays for the kWh that are left at the end of the year, after
# netting (salderen). It replaces the feed-in rate for those kWh, so it is not
# a part of it. ENGIE sends it for the time that netting exists.
AFTER_NETTING_ID = "E_Netto_Teruglevering"

# The supply rate of a contract with fixed rates.
SUPPLY_IDS = ("E_Totaal_Tarief_Levering", "G_Totaal_Tarief_Levering")


@dataclass
class TariffView:
    """The rates that apply now, VAT included.

    A field is None when ENGIE sent no part for it.
    """

    tariff: float | None = None
    low: float | None = None
    feed_in: float | None = None
    standing_charge: float | None = None
    # Every part that ENGIE sent, also those of a later period.
    entries: list[MGWTariff] = field(default_factory=list)


def tariff_view(entries: list[MGWTariff], now: datetime, has_single_tariff: bool) -> TariffView:
    """Add up the parts that apply at a moment.

    ENGIE sends the peak, off-peak and single rate for every connection, so
    ``has_single_tariff`` says which one the customer pays.
    """
    current = [entry for entry in entries if _applies_at(entry, now)]
    usage = [entry for entry in current if _word(entry.use_for_feed_in) != "YES"]
    feed_in = [
        entry for entry in current
        if _word(entry.use_for_feed_in) in ("YES", "ALSO") and entry.id != AFTER_NETTING_ID
    ]
    main_types = ("SINGLE", "PEAK") if has_single_tariff else ("PEAK", "SINGLE")
    return TariffView(
        tariff=_rate_per_unit(usage, main_types),
        low=_rate_per_unit(usage, ("OFFPEAK",)),
        feed_in=_rate_per_unit(feed_in, main_types),
        standing_charge=_charge_per_day(usage, now),
        entries=entries,
    )


def usage_rate(
    entries: list[MGWTariff], moment: datetime, *, is_peak: bool, has_single_tariff: bool
) -> float | None:
    """What one kWh or m3 costs at a moment, without the price of a dynamic contract."""
    usage = [e for e in entries if _applies_at(e, moment) and _word(e.use_for_feed_in) != "YES"]
    if has_single_tariff:
        return _rate_per_unit(usage, ("SINGLE", "PEAK"))
    return _rate_per_unit(usage, ("PEAK", "SINGLE") if is_peak else ("OFFPEAK", "SINGLE"))


def has_supply_rate(entries: list[MGWTariff], moment: datetime) -> bool:
    """Whether the contract has a fixed supply rate at a moment."""
    return any(entry.id in SUPPLY_IDS and _applies_at(entry, moment) for entry in entries)


def _word(value: object) -> str:
    return str(value or "").upper()


def _applies_at(entry: MGWTariff, now: datetime) -> bool:
    has_started = entry.date_start is None or entry.date_start <= now
    has_ended = entry.date_end is not None and entry.date_end <= now
    return has_started and not has_ended


def _all_in(entry: MGWTariff) -> float | None:
    """``price_ex`` plus ``tax``; None when the entry carries neither."""
    if entry.price_ex is None and entry.tax is None:
        return None
    return (entry.price_ex or 0.0) + (entry.tax or 0.0)


def _sum(amounts: Iterable[float | None]) -> float | None:
    known = [amount for amount in amounts if amount is not None]
    return round(sum(known), 6) if known else None


def _rate_per_unit(entries: list[MGWTariff], tariff_types: tuple[str, ...]) -> float | None:
    """The rate per kWh or m3, of the first type that ENGIE sent."""
    per_unit = [entry for entry in entries if _word(entry.unit_of_measure) == "PER_UNIT"]
    for tariff_type in tariff_types:
        rate = _sum(_all_in(entry) for entry in per_unit if _word(entry.tariff_type) == tariff_type)
        if rate is not None:
            return rate
    return None


def _charge_per_day(entries: list[MGWTariff], now: datetime) -> float | None:
    """What a day costs without any usage. The tax reduction makes it lower."""
    days_covered = {"DAY": 1, "YEAR": 366 if isleap(now.year) else 365}
    return _sum(
        None if (amount := _all_in(entry)) is None else amount / days
        for entry in entries
        if (days := days_covered.get(_word(entry.unit_of_measure)))
    )
