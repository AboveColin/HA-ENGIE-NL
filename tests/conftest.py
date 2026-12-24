"""Fixtures for the ENGIE Energie NL integration tests.

The harness is pytest-homeassistant-custom-component. The integration is
symlinked into its ``testing_config/custom_components`` (see the README's
development section), and ``enable_custom_integrations`` is on for every test.
The engie_nl library is faked at its two entry points, ``OktaAuth`` and
``EngieClient``, with objects that return the models the coordinator expects.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from engie_nl import (
    Consumption,
    ConsumptionSeries,
    DocumentRef,
    EngieAuthError,
    EstimationCosts,
    Mandate,
    MeteringPoint,
    MeterReadings,
    OutageMessage,
    Reading,
    Register,
    TokenSet,
    Transaction,
    User,
)
from engie_nl.generated import P4, AddressMetaData, HappyHoursResponse, MGWTariffsResponse, WarmWelcomeResponse

from custom_components.engie_nl.const import CONF_CUSTOMER_ID, CONF_TOKENS, DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"

EAN_E = "871694840000000001"
EAN_G = "871694840000000002"
CUSTOMER = "K01234567"
TOKENS = TokenSet(access_token="okta-access", refresh_token="okta-refresh", expires_at=9_999_999_999.0)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request: pytest.FixtureRequest) -> None:
    """Every test loads the custom component.

    The recorder has to exist before Home Assistant does, so a test that uses
    it gets it first.
    """
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_mock")
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture(autouse=True)
async def unload_entries(request: pytest.FixtureRequest) -> AsyncGenerator[None]:
    """Stop the timers of the integration after each test."""
    yield
    if "hass" in request.fixturenames:
        hass = request.getfixturevalue("hass")
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)


def make_user() -> User:
    return User.from_api(
        {
            "customer_id": CUSTOMER,
            "email": "klant@example.com",
            # Carried in the real /user body and kept out of the model, so they
            # reach diagnostics through raw and nothing else. The redaction
            # test reads them back by value.
            "gender": "V",
            "payment_method": "INCASSO",
            "phone_number": "0600000000",
            "external_contract_id": "EXT-0000001",
            "delivery_addresses": [
                {
                    "id": "adr-1",
                    "street": "Straat",
                    "house_nr": "1",
                    "zip_code": "1234AB",
                    "city": "Stad",
                    "zip_code": "1234AB",
                    "house_nr": "1",
                    "metering_points": [
                        {"ean": EAN_E, "type": "E", "smart": True, "readable": True,
                         "has_data": True, "single_tariff": False, "prepayment_amount": 187,
                         "grid_owner_name": "Netbeheerder Test", "grid_owner_ean": "8700000000001",
                         "profile_category": "E1A", "sjv_normal": 1111, "sjv_low": 2222,
                         "sjv_return_normal": 3333, "sjv_return_low": 4444,
                         "current_product": {"name": "ENGIE Opgewekt", "start_date": "2026-09-09"}},
                        {"ean": EAN_G, "type": "G", "smart": True, "readable": True,
                         "has_data": True, "single_tariff": True, "sjv_single": 5555,
                         "grid_owner_name": "Netbeheerder Test"},
                    ],
                }
            ],
        }
    )


def make_hourly_usage() -> list[P4]:
    """Two full days, shaped like the live answer of 2026-12-24, and a day in progress."""

    def hours(day: int, count: int, value: float) -> list[dict]:
        return [
            {"start_date": f"2026-09-{day:02d}T{hour:02d}:00:00+02:00", "peak": 7 <= hour < 23,
             "value": value, "is_estimated": False}
            for hour in range(count)
        ]

    return [
        P4.from_api({"ean": EAN_E, "data": {
            "type": "E", "unit": "Wh",
            "usage": hours(5, 24, 100) + hours(6, 24, 250) + hours(7, 9, 900),
            "return": hours(5, 24, 10) + hours(6, 24, 50) + hours(7, 9, 0)}}),
        P4.from_api({"ean": EAN_G, "data": {
            "type": "G", "unit": "m3",
            "usage": hours(5, 24, 0.1) + hours(6, 24, 0.485) + hours(7, 9, 0.5), "return": []}}),
    ]


def make_consumptions() -> list[ConsumptionSeries]:
    """One row per month, as measured live, plus an estimate for a later month."""

    def row(day: date, normal: float, low: float | None = None, back: float | None = None) -> Consumption:
        return Consumption(day=day, normal=normal, low=low, return_normal=back, return_low=None)

    month = dt_util.now().date().replace(day=1)
    later = month.replace(year=month.year + 1)
    return [
        ConsumptionSeries(
            ean=EAN_E, data=[row(month, 95.0, 80.0, 12.0), row(later, 60.0, 50.0, 9.0)], error=None
        ),
        ConsumptionSeries(ean=EAN_G, data=[row(month, 45.0), row(later, 15.0)], error=None),
    ]


def make_readings() -> list[MeterReadings]:
    def reg(name: str, kind: str, seq: int, value: int) -> Register:
        return Register(name=name, kind=kind, sequence=seq, readings=[
            Reading(day=date(2026, 9, 1), value=value - 40, source="P4", description=None),
            Reading(day=date(2026, 9, 7), value=value, source="P4", description=None),
        ])

    return [
        MeterReadings(ean=EAN_E, registers=[
            reg("Normaal", "consumption", 1, 12000),
            reg("Dal", "consumption", 2, 9000),
            reg("Normaal", "return", 1, 3000),
            reg("Dal", "return", 2, 1000),
        ]),
        MeterReadings(ean=EAN_G, registers=[reg("Gas", "consumption", 1, 700)]),
    ]


def make_estimations() -> EstimationCosts:
    return EstimationCosts.from_api(
        {"prepayment_amount_current": 187, "prepayment_amount_advice": 195.5, "prepayment_amount_min": 150,
         "prepayment_amount_max": 250, "total_estimated_nota_amount": 2244.0, "number_of_prepayments_left": 11}
    )


def make_transactions() -> list[Transaction]:
    return [
        Transaction.from_api({"id": "t1", "date": "2026-09-27", "amount": -187.0, "status": "OPEN", "type": "prepayment",
                              "description": "Termijnbedrag september"}),
        Transaction.from_api({"id": "t0", "date": "2026-08-27", "amount": -187.0, "status": "PAID", "type": "prepayment"}),
    ]


def make_tariffs() -> MGWTariffsResponse:
    """One contract's rates in the shape /api/v1/tariffs declares.

    Invented from the app's model, not copied from a response: the endpoint
    refuses an EAN before its delivery starts, so no real body exists yet. The
    numbers are the signed ENGIE Opgewekt rates so a wrong grouping in the
    coordinator shows up as a wrong sensor here.
    """
    return MGWTariffsResponse.from_api(
        {
            "tariffs": [
                {"ean": EAN_E, "tariff_type": "PEAK", "unit_of_measure": "PER_UNIT",
                 "use_for_feed_in": "NO", "price_ex": 0.22787, "tax": 0.04788,
                 "date_start": "2026-09-09T00:00:00+02:00", "description": "Enkeltarief"},
                {"ean": EAN_E, "tariff_type": "OFFPEAK", "unit_of_measure": "PER_UNIT",
                 "use_for_feed_in": "NO", "price_ex": 0.19787, "tax": 0.04788},
                {"ean": EAN_E, "tariff_type": "PEAK", "unit_of_measure": "PER_UNIT",
                 "use_for_feed_in": "YES", "price_ex": 0.05, "tax": 0.0},
                {"ean": EAN_E, "tariff_type": "SINGLE", "unit_of_measure": "DAY",
                 "use_for_feed_in": "NO", "price_ex": 0.30445, "tax": 0.06393},
                {"ean": EAN_G, "tariff_type": "SINGLE", "unit_of_measure": "PER_UNIT",
                 "use_for_feed_in": "NO", "price_ex": 1.23011, "tax": 0.27353},
                {"ean": EAN_G, "tariff_type": "SINGLE", "unit_of_measure": "DAY",
                 "use_for_feed_in": "NO", "price_ex": 0.19486, "tax": 0.04092},
            ],
            "types": [{"ean": EAN_E, "is_single": False}, {"ean": EAN_G, "is_single": True}],
        }
    )


@pytest.fixture
def mock_client() -> Generator[MagicMock, None, None]:
    """A fake EngieClient whose reads return the fixtures above."""
    client = MagicMock()
    client.get_user = AsyncMock(return_value=make_user())
    client.get_consumptions = AsyncMock(return_value=make_consumptions())
    client.meter.p4_readings = AsyncMock(return_value=make_hourly_usage())
    client.get_meter_readings = AsyncMock(return_value=make_readings())
    client.get_estimations = AsyncMock(return_value=make_estimations())
    client.get_transactions = AsyncMock(return_value=make_transactions())
    client.get_day_ahead_prices = AsyncMock(return_value=[])
    client.get_documents = AsyncMock(return_value=[DocumentRef.from_api(
        {"reference": "doc-1", "title": "Termijnnota september", "date": "2026-09-01",
         "display_name": "Termijnnota Testpersoon september"})])
    client.get_mandates = AsyncMock(return_value=[
        Mandate.from_api({"ean": EAN_E, "data": {"approval_version": "2", "start_date": "2026-09-09"}}),
    ])
    client.get_mer_periods = AsyncMock(return_value=[])
    client.get_outages = AsyncMock(return_value=[
        OutageMessage.from_api(
            {"id": "o1", "title": "Onderhoud", "description": "Kortdurende storing",
             "hyperlink": {"ref": "https://engie.nl/storing", "text": "meer"}}
        ),
    ])
    client.tariffs.get = AsyncMock(return_value=make_tariffs())
    client.account.welcome = AsyncMock(return_value=WarmWelcomeResponse.from_api(
        {"message": "Goedenavond. Morgen is stroom het goedkoopst rond 15 uur.",
         "meteorological_context": {"weather_description": "RAINY",
                                    "sunrise_at": "2026-09-08T07:00:00+02:00",
                                    "sunset_at": "2026-09-08T20:13:00+02:00"}}))
    client.happy_hour.hours = AsyncMock(return_value=HappyHoursResponse.from_api(
        {"eligible": False, "discount_percentage": 0, "discount_threshold": 0, "happy_hours": []}))
    client.address.metadata = AsyncMock(return_value=AddressMetaData.from_api(
        {"construction_year": 1935, "type": "Etagewoning", "energy_label": "G",
         "surface_size": 70, "sale_rent": "Huurwoning"}))
    client.tokens = TOKENS
    with (
        patch("custom_components.engie_nl.EngieClient", return_value=client),
        patch("custom_components.engie_nl.config_flow.EngieClient", return_value=client),
    ):
        yield client


@pytest.fixture
def mock_auth() -> Generator[MagicMock, None, None]:
    """A fake OktaAuth that logs in for the right password and refuses the rest."""
    auth = MagicMock()

    async def login(username: str, password: str) -> TokenSet:
        if password == "goed":
            return TOKENS
        raise EngieAuthError("nope")

    auth.login = AsyncMock(side_effect=login)
    auth.refresh = AsyncMock(return_value=TOKENS)
    auth.submit_email_code = AsyncMock(return_value=TOKENS)
    browser = MagicMock()
    browser.url = "https://login.engie.nl/oauth2/default/v1/authorize?x=1"
    browser.state = "st"
    browser.verifier = "v"
    auth.begin_browser_login = MagicMock(return_value=browser)
    auth.finish_browser_login = AsyncMock(return_value=TOKENS)
    with (
        patch("custom_components.engie_nl.OktaAuth", return_value=auth),
        patch("custom_components.engie_nl.config_flow.OktaAuth", return_value=auth),
    ):
        yield auth


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"ENGIE {CUSTOMER}",
        unique_id=CUSTOMER,
        data={"username": "klant@example.com", CONF_CUSTOMER_ID: CUSTOMER, CONF_TOKENS: TOKENS.to_dict()},
    )
