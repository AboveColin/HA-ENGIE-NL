# ENGIE Energie NL for Home Assistant

Reads your Mijn ENGIE account into Home Assistant: meter readings per register,
the last day's consumption and return per connection, the contract's own rates
and standing charge, your termijnbedrag and ENGIE's advice for it, the projected
year total, open invoices, outages, and optionally the day-ahead prices of
ENGIE's dynamic contract.

It uses the same private gateway the ENGIE app uses, through the
[engie-nl](https://github.com/AboveColin/engie-nl) Python package. ENGIE does
not document or support that API; when it changes, this integration breaks
until it is updated.

[![Validate](https://github.com/AboveColin/HA-ENGIE-NL/actions/workflows/validate.yaml/badge.svg)](https://github.com/AboveColin/HA-ENGIE-NL/actions/workflows/validate.yaml)
[![Tests](https://github.com/AboveColin/HA-ENGIE-NL/actions/workflows/tests.yml/badge.svg)](https://github.com/AboveColin/HA-ENGIE-NL/actions/workflows/tests.yml)

## What you get

One device per connection (EAN) and one for the account.

| Device | Entity | Unit | Notes |
|---|---|---|---|
| Elektriciteit | Meter reading normal / low | kWh | cumulative, usable in the Energy dashboard |
| Elektriciteit | Meter reading return normal / low | kWh | teruglevering, cumulative |
| Elektriciteit | Consumption last day, Return last day | kWh | the last full day the smart meter reported; attributes hold the date and the split |
| Elektriciteit | Consumption this month, Return this month | kWh | the month so far |
| Elektriciteit | Tariff, Tariff low, Feed-in tariff | EUR/kWh | the contract's own rates, all-in |
| Gas | Meter reading | m3 | cumulative |
| Gas | Consumption last day | m3 | the last full day the smart meter reported |
| Gas | Consumption this month | m3 | the month so far |
| Gas | Tariff | EUR/m3 | all-in |
| both | Standing charge | EUR/day | vastrecht |
| both | Product | | the supplying product, with start and end date as attributes |
| both | Delivering | on/off | whether ENGIE actually supplies this connection yet |
| both | Smart meter, Data mandate | on/off | diagnostic |
| both | Last reading date | | diagnostic |
| Account | Monthly payment, Monthly payment advice | EUR | termijnbedrag now and ENGIE's advice, with min/max as attributes |
| Account | Estimated year total | EUR | |
| Account | Open amount | EUR | sum of invoices with status OPEN |
| Account | Last transaction | EUR | date, description and status as attributes |
| Account | Message of the day | | ENGIE's daily line, which names tomorrow's cheapest hour |
| Account | Outage | on/off | ENGIE has posted a message |
| Account | Outage messages, Documents, Monthly reports, Energy label | | diagnostic |
| Account | Day-ahead electricity / gas price | EUR/kWh, EUR/m3 | only when enabled in options |
| Account | Cheapest 1, 2, 3 and 4 hours | time | start of the cheapest consecutive hours for electricity, with the end and the average price as attributes; only with day-ahead prices enabled |
| Account | Electricity cheap now | on/off | on in the six cheapest hours of the day; only with day-ahead prices enabled |
| Account | Happy Hours | calendar | the Happy Hours ENGIE announced; disabled when your contract does not have them |

### Hourly usage in the Energy dashboard

ENGIE has your usage per hour, one day later. The integration writes it to the
statistics of Home Assistant, on the hour it belongs to. The first time it also
fetches up to 180 days of history.

1. Go to **Settings > Dashboards > Energy**.
2. Under **Electricity grid**, select **Add consumption** and choose **ENGIE
   Elektriciteit ... consumption**. With solar panels, add **ENGIE Elektriciteit
   ... return** as return to grid.
3. Under **Gas consumption**, choose **ENGIE Gas ... consumption**.

Do not add the meter readings as well, or your usage counts twice.

The integration also writes what each of those hours cost. To see it, choose
**Use an entity tracking the total costs** in the same dialog, and select
**ENGIE Elektriciteit ... cost** or **ENGIE Gas ... cost**.

- An hour costs its usage times the tariff of that hour: supply and energy tax,
  VAT included. The fixed daily charges are not in it, so the total is lower
  than your bill. The Standing charge sensor shows those.
- On a dynamic contract the market price of the hour is added. This has not
  been compared with a real dynamic contract yet.
- An hour without a known price gets no cost, instead of a cost that is too low.
- There is no compensation for return yet. While feed-in is netted (salderen),
  what a kWh is worth depends on your usage over the whole year. Netting ends on
  1 January 2027.

### The cheapest hours

The cheapest hours are chosen over the whole day and stay the same during the
day. When they are over, the sensor shows tomorrow's, as soon as ENGIE has
published those prices. To start a device at that time:

```yaml
triggers:
  - trigger: time
    at: sensor.engie_k01234567_cheapest_3_hours
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.dishwasher
```

### Before a contract starts

ENGIE reports a connection as a smart, readable meter well before it supplies
it, and refuses every data endpoint until it does. The **Delivering** binary
sensor is that state: it reads `has_data` from the account record, which is what
the gateway itself checks. While it is off, the consumption, reading and tariff
sensors have nothing to show, and the integration does not ask for them.

### How the tariff sensors add up

ENGIE prices each part separately, such as supply, energy tax and the grid
operator. The sensors add up the parts that apply today, VAT included.

| Sensor | What it adds up |
|---|---|
| Tariff, Tariff low | supply and energy tax |
| Standing charge | the fixed supply charge and the grid operator's charge. For electricity also the reduction of the energy tax (vermindering energiebelasting), which can make it negative |
| Feed-in tariff | the feed-in rate and energy tax, less ENGIE's feed-in costs (terugleverkosten). This is for a kWh that is netted (salderen). For the kWh left at the end of the year ENGIE pays another rate, `E_Netto_Teruglevering` in the attributes |

On a dynamic contract the market price is not one of these parts. Add the
day-ahead price to the Tariff for the full price per kWh or m3.

The `entries` attribute of the Tariff sensor lists every part with its `id` and
its period, also the parts of a period that is still to come.

ENGIE receives smart-meter data once a day, so the default update interval is
one hour. Values are what ENGIE has processed, not a live meter; for live power
use your P1 reader.

## Installation

Through HACS as a custom repository (`https://github.com/AboveColin/HA-ENGIE-NL`,
category Integration), then restart Home Assistant and add "ENGIE Energie NL"
under Settings, Devices & services.

## Login

Enter the email address and password of your Mijn ENGIE account. ENGIE then
emails a one-time code, and the next screen asks for it. The code expires after
a few minutes; if it does, start the setup again to get a new one.

The password and the code are used once and are not stored. The integration
keeps only the resulting session and renews it by itself, so you are not asked
for a code again unless the session is lost, which triggers a reauth prompt.

If your account uses a factor other than email, the flow shows a link instead.
Open it, log in, and copy the address the browser then fails to open (it starts
with `engie://login/okta/callback?code=`) into the form.

## Development

```sh
uv venv .venv && uv pip install pytest-homeassistant-custom-component -e ../engie-nl
# the harness loads custom components from its own testing_config directory
ln -s "$PWD/custom_components/engie_nl" \
  "$(.venv/bin/python -c 'import pytest_homeassistant_custom_component as p, pathlib; print(pathlib.Path(p.__file__).parent / "testing_config" / "custom_components")')/engie_nl"
.venv/bin/pytest
```

`pylint` run from this directory reports `E0611: No name ... in module 'engie_nl'`
for every import from the library. That is a name clash: the component directory
is also called `engie_nl`, and pylint puts `custom_components/` on its path. Home
Assistant imports the component as `custom_components.engie_nl`, so the clash does
not exist at runtime; the tests are the check.

## Privacy

Diagnostics redact tokens, your customer number, EANs, names, address and bank
account, along with your payment method, energy label profile and the
standaardjaarverbruik of each register. The netbeheerder's name and EAN are
kept: they name a public company, not you, and they are what a connection
problem is read from. Nothing is sent anywhere except to ENGIE's own servers.

## Credits

Uses the [`engie-nl`](https://github.com/AboveColin/engie-nl) client library.

## Supporting the project

This project is free and stays free. If it is useful to you, you can support its
development through [GitHub Sponsors](https://github.com/sponsors/AboveColin).
Sponsorship is voluntary and unlocks nothing: every feature, fix and security
update ships in the public release.

## License

MIT
