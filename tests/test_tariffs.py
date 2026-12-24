"""Rates are the sum of the parts that apply today (issue #4).

The gas amounts are those that @hansbrouwerz posted in issue #4 and checked
against the ENGIE app. The electricity amounts are round numbers, in the shape
of a live response of 2026-12-24.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from engie_nl.generated import MGWTariff

from custom_components.engie_nl.tariffs import tariff_view

CET = timezone(timedelta(hours=1))
CONTRACT_START = "2026-09-09T00:00:00+02:00"
NEW_YEAR = "2027-01-01T00:00:00+01:00"
CONTRACT_END = "2027-09-09T00:00:00+02:00"
DECEMBER = datetime(2026, 12, 24, 14, tzinfo=CET)
JANUARY = datetime(2027, 1, 2, 14, tzinfo=CET)


def part(tariff_id: str, price_ex: float, tax: float, *, unit: str = "PER_UNIT", kind: str = "SINGLE",
         feed_in: str = "NO", start: str | None = CONTRACT_START, end: str | None = NEW_YEAR) -> MGWTariff:
    return MGWTariff.from_api({
        "id": tariff_id, "price_ex": price_ex, "tax": tax, "unit_of_measure": unit,
        "tariff_type": kind, "use_for_feed_in": feed_in, "date_start": start, "date_end": end,
    })


# In the order ENGIE uses: the parts of next year come after those of this year.
GAS = [
    part("G_Tarief_Energiebelasting", 0.60066, 0.126139),
    part("G_Tarief_Netwerkkosten", 0.6031, 0.126651, unit="DAY"),
    part("G_Tarief_Vastekosten", 0.188840, 0.039656, unit="DAY"),
    part("G_Tarief_Energiebelasting", 0.61628, 0.129419, start=NEW_YEAR, end=CONTRACT_END),
    part("G_Tarief_Vastekosten", 0.188840, 0.039656, unit="DAY", start=NEW_YEAR, end=CONTRACT_END),
    part("G_Tarief_Netwerkkosten", 0.7114, 0.149394, unit="DAY", start=NEW_YEAR, end=CONTRACT_END),
]


def test_gas_uses_the_parts_of_this_year() -> None:
    view = tariff_view(GAS, DECEMBER, has_single_tariff=True)
    assert view.tariff == pytest.approx(0.726799)
    assert view.standing_charge == pytest.approx(0.958247)
    assert (view.low, view.feed_in) == (None, None)
    assert view.entries == GAS


def test_gas_uses_the_parts_of_next_year_from_new_year_on() -> None:
    midnight = datetime(2027, 1, 1, tzinfo=CET)
    for moment in (midnight, JANUARY):
        view = tariff_view(GAS, moment, has_single_tariff=True)
        assert view.tariff == pytest.approx(0.745699)
        assert view.standing_charge == pytest.approx(1.08929)
    just_before = tariff_view(GAS, midnight - timedelta(seconds=1), has_single_tariff=True)
    assert just_before.tariff == pytest.approx(0.726799)


ELECTRICITY = [
    part(tariff_id, price + (0.02 if kind == "PEAK" and supply else 0), tax, kind=kind, feed_in=feed_in)
    for kind in ("SINGLE", "PEAK", "OFFPEAK")
    for tariff_id, price, tax, feed_in, supply in (
        ("E_Totaal_Tarief_Levering", 0.10, 0.02, "NO", True),
        ("E_Tarief_Energiebelasting", 0.10, 0.01, "ALSO", False),
        ("E_Totaal_Tarief_Teruglevering", 0.10, 0.02, "YES", True),
        ("E_Tarief_Invoedingskosten", -0.10, -0.02, "YES", False),
        ("E_Netto_Teruglevering", 0.13, 0.0, "YES", False),
    )
] + [
    part("E_Tarief_Netwerkkosten", 1.00, 0.20, unit="DAY"),
    part("E_Tarief_Vastekosten", 0.30, 0.06, unit="DAY"),
    part("E_Vermindering_E_belasting", -1.40, -0.30, unit="DAY"),
]


@pytest.mark.parametrize(("has_single_tariff", "tariff", "feed_in"), [(True, 0.23, 0.11), (False, 0.25, 0.13)])
def test_electricity(has_single_tariff: bool, tariff: float, feed_in: float) -> None:
    view = tariff_view(ELECTRICITY, DECEMBER, has_single_tariff)
    assert view.tariff == pytest.approx(tariff)
    assert view.low == pytest.approx(0.23)
    # Feed-in rate and energy tax, less the costs, without the rate after netting.
    assert view.feed_in == pytest.approx(feed_in)
    assert view.standing_charge == pytest.approx(-0.14)


def test_a_charge_per_year_counts_per_day() -> None:
    view = tariff_view([part("X", 365.0, 0.0, unit="YEAR")], DECEMBER, has_single_tariff=True)
    assert view.standing_charge == pytest.approx(1.0)


def test_nothing_that_applies_is_unknown_and_not_zero() -> None:
    later = [part("X", 0.1, 0.02, start=NEW_YEAR, end=None), part("X", 1, 0.2, unit="DAY", start=NEW_YEAR)]
    view = tariff_view(later, DECEMBER, has_single_tariff=True)
    assert (view.tariff, view.low, view.feed_in, view.standing_charge) == (None,) * 4
    assert tariff_view(later, JANUARY, has_single_tariff=True).tariff == pytest.approx(0.12)
