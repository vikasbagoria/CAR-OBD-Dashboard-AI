<div align="center">

# CAR OBD Dashboard AI

**Plug a ₹500 ELM327 Bluetooth scanner into your car, and see everything its computers know: live, in plain English, on your Mac or Windows PC.**

Live gauges · health check · per-cylinder misfires · mileage and trip cost · past-trip replays ·
and a reverse-engineering lab that cracks the manufacturer's **hidden** engine data.
Works with any AI assistant: Claude, ChatGPT, Cursor, Antigravity, Gemini.

**macOS (Apple Silicon)** · **Windows 10/11** · **Python 3.11+** · **any ELM327 Bluetooth adapter** · **read-only, never writes to the car**

**[Website](https://navyansh1.github.io/CAR-OBD-Dashboard-AI/)** · **[navygeeks.in](https://www.navygeeks.in)** · **[YouTube](https://www.youtube.com/@navygeeks)**

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/hero-light.png">
  <img alt="Live dashboard: engine speed and road speed gauges, engine temperature, battery, cylinder health and Hyundai hidden data" src="docs/screenshots/hero-dark.png">
</picture>

<sub>A real recorded drive of a 2015 Hyundai Creta, played back with <code>./start.sh --replay</code>.</sub>

</div>

---

## Why this exists

A normal OBD app shows you a handful of numbers. Your car's computers know far more: misfires for
each cylinder, the engine's own self-test results, build dates, and whole blocks of private data the
manufacturer never documents. This project reads all of it, explains it in everyday language, and
decodes the hidden parts by watching how they move while you drive.

It was built and tested on two real cars: a **2015 Hyundai Creta 1.6 petrol** and a **2010 Maruti Suzuki Swift 1.2 (K12M)**.

## What you get

| | |
|---|---|
| **Live readings** | 25–30 sensors per car with sparklines, low/high, and an **ⓘ** on every value explaining what it is and what's normal |
| **Cylinder health** | Misfire count for each cylinder, this trip and the last 10 trips |
| **Health check** | Fault codes (confirmed, developing, permanent), readiness self-tests, the engine's own **lab results** (catalytic converter, O2 sensors, valve timing, heater resistance) |
| **CNG / tune-up check** | What is pulling performance down: air-fuel mixture (fuel trims), oxygen sensor, throttle body and idle, misfires, spark. On a CNG car you mark the fuel in use and every check is split **petrol against CNG**, so you can tell an engine fault from a gas-kit fault |
| **Mileage & trip** | Live km/L, trip average, fuel used, **trip cost in ₹**, money spent idling, 0–60 / 0–100 timers, fill-up calibration |
| **Past trips** | Every trip saved with second-by-second charts (speed, rpm, fuel burn, load, throttle, spark timing), synced crosshair with exact timestamps, highlights. Drives logged by a **phone OBD app** can be imported and reviewed the same way |
| **My car** | VIN decode, ECU software and calibration, body-computer build date, every computer that answered on the CAN bus |
| **Hidden data lab** | Correlates the manufacturer's undocumented data blocks against known values to identify fields and their formulas, plus a **switch finder** that shows which bit flips when you press the brake |
| **Under the hood** | Every raw number, full module replies, decoding math, the live conversation with the car, a passive CAN monitor |
| **Two cars, one dashboard** | Car profiles with auto-detection (Hyundai Creta, Suzuki Swift), separate trips and data per car |
| **Self-healing Bluetooth** | A tiny bridge (an app on macOS, a background process on Windows) that keeps the adapter link open and repairs dropped links in seconds. On macOS it also survives the Bluetooth serial bug |

## Screenshots

| Health check | Past trips |
|---|---|
| ![Health check: All good verdict, fault codes, self-tests](docs/screenshots/health-check.png) | ![Past trips with second-by-second charts and crosshair](docs/screenshots/past-trips.png) |
| **Hidden Hyundai data** | **My car** |
| ![Hidden data lab: discoveries and byte maps](docs/screenshots/hidden-data.png) | ![Car identity and computers found](docs/screenshots/my-car.png) |
| **Mileage & trip** | **Under the hood** |
| ![Mileage, fuel used, trip cost](docs/screenshots/mileage-trip.png) | ![Computers in detail with raw replies](docs/screenshots/under-the-hood.png) |
| **Second car: Suzuki Swift** | **Light theme** |
| ![Swift profile with its own emblem and readings](docs/screenshots/swift-live.png) | ![Light theme health check](docs/screenshots/light-health.png) |

## Quick start (macOS)

Requirements: a Mac (Apple Silicon tested), Python 3.11+, Xcode command line tools
(`xcode-select --install`), and any ELM327 Bluetooth adapter.

```bash
git clone https://github.com/navyansh1/CAR-OBD-Dashboard-AI.git
cd CAR-OBD-Dashboard-AI
./setup.sh
```

**Try it without a car.** This replays real recorded drives:

```bash
./start.sh --replay
```

**Use it with your car:**

1. Plug the adapter into the OBD port (under the dashboard, driver's side) and turn the ignition on.
2. Pair it in **System Settings › Bluetooth** (it usually appears as `OBDII`).
3. Run `./start.sh`. On first run, macOS asks whether **OBD Bridge** may use Bluetooth: click **Allow**.
4. The dashboard opens at <http://127.0.0.1:8327>.

## Quick start (Windows)

Requirements: Windows 10 or 11, Python 3.11+ (`winget install Python.Python.3.13`), and any ELM327
**classic Bluetooth** adapter. No compiler is needed. Run these in PowerShell or Command Prompt:

```bat
git clone https://github.com/navyansh1/CAR-OBD-Dashboard-AI.git
cd CAR-OBD-Dashboard-AI
.\setup.bat
```

**Try it without a car.** This replays real recorded drives:

```bat
.\start.bat --replay
```

**Use it with your car:**

1. Plug the adapter into the OBD port and turn the ignition on.
2. Pair it in **Settings › Bluetooth & devices › Add device** (it usually appears as `OBDII`; the PIN is `1234` or `0000`).
3. Run `.\start.bat`. It starts the Bluetooth bridge in the background and opens the dashboard at <http://127.0.0.1:8327>.
4. Press `Ctrl+C` to stop the dashboard. `.\stop.bat` stops the dashboard and the bridge.

If the dashboard stays on "Connecting to adapter…", it shows the reason under the status, and `logs\bridge.log` has the details.
The bridge looks for a paired device named `OBDII`, or one whose name starts with `OBD`, `ELM` or `V-LINK`.
For an adapter with another name, list what Windows sees and tell the bridge which one to use:

```bat
.venv\Scripts\python.exe bt_bridge_win.py --list
set OBD_BT_NAME=MyAdapterName
.\start.bat
```

(In PowerShell that is `$env:OBD_BT_NAME = "MyAdapterName"`.) `OBD_COM_PORT=COM5` picks a serial port outright,
and `.\start.bat --port COM5` skips the bridge and reads the port directly.

## Recording on a phone, reviewing on the laptop

You don't have to take the laptop along. Log the drive with a phone OBD app, then open **Past trips**
and press **Choose recording files**. Each recording goes through the same trip computer and engine
check-up as a live drive and is saved as a trip.

1. Install **Car Scanner ELM OBD2** (Android or iPhone) and connect it to the adapter. An adapter talks
   to one device at a time, so the phone and the laptop can't both be connected. An iPhone needs a
   Bluetooth LE ("4.0") or Wi-Fi adapter; the common classic-Bluetooth ELM327 only pairs with Android
   and laptops.
2. The app records only what is on its screen. Put these on one dashboard page: Engine RPM, Vehicle
   speed, Engine coolant temperature, Calculated engine load, Intake manifold absolute pressure, Intake
   air temperature, Timing advance, Short term fuel trim (bank 1), Long term fuel trim (bank 1),
   Oxygen sensor 1 voltage (bank 1), Throttle position. Fewer sensors means each is read more often.
   Some cars have no Oxygen sensor 1 voltage and offer **Oxygen sensor 1 Wide Range Equivalence ratio**
   instead; add that one.
   Fuel use is worked out from intake pressure and intake air temperature; without them the engine
   computer's own **Engine fuel rate** is used if it was recorded.
3. Check that **Data recording** is switched on, drive with that page open, and tap **Disconnect** at
   the end. That saves the file. If you turn to another page on the way, the sensors on the page you
   left stop being logged, and the review has a hole there.
4. In **Data recording**, share the file as **CSV #1 (vertical)** and get it onto the laptop. Keep the
   file's name (`2026-12-03 08-15-22.csv`): the date of the trip is read from it.

**Nothing to choose: OBD2 Logger** (iPhone, free and open source). It asks the car which standard
sensors it has and logs every one of them, so there is no page to set up and nothing drops out when
you look at another screen. Add the car with the Generic OBD2 profile, leave **Raw hex** off, press
**Start logging**, and **Stop** at the end. Tap the session in its list to share the CSV; the files
are also in the Files app under On My iPhone > OBD2 Logger. Two things to know: it needs a Bluetooth
LE adapter (it can't use a Wi-Fi one), and because it reads every sensor in turn, each one comes
round only once every few seconds. The trip figures and the check-up work at that pace; the oxygen
sensor's flip count is left out and the hard-pull figures need a longer drive. Its list of sensors has
no wide range oxygen sensor, so on a car whose front sensor is of that kind the oxygen sensor check
stays empty. Some engine computers give intake pressure in steps of 10 kPa and the app writes the
step count (4 at idle); the importer multiplies such a recording by 10 and says so.

Also read: **Torque Pro** track logs (Android, `trackLog-....csv`), other apps that write one column
per sensor with a time column, and this dashboard's own `logs/drive-*.csv`. Sensor names are matched
on key words and mph, °F and psi are converted; only English sensor names are known. To see what a
file contains without importing it:

```bash
.venv/bin/python phone_import.py "2026-12-03 08-15-22.csv"       # Windows: .venv\Scripts\python
```

What a phone recording can't give:

- **Petrol or CNG.** You say which fuel the car was on when you import, one choice per file. For a
  petrol-against-CNG comparison, record one file on each fuel in the same outing and import both
  together: recordings made within half an hour of each other become one trip.
- **Misfire counters and fault codes.** A phone log holds live readings only, so those two checks stay
  empty on imported trips. The same goes for the car maker's hidden data.
- **Speed of reading.** A phone app usually reads each sensor less often than this dashboard does, so
  the oxygen sensor's flip count and the comparison on hard pulls need more driving to fill in.

What the importer has been checked against: for Car Scanner, two real recordings exported from an
iPhone as CSV #1 (a 55-minute drive and 12 minutes of idling); for OBD2 Logger, a real 94-minute drive
recorded on an iPhone in a 2023 Renault Triber; for Torque Pro, only files
written to match its published layout. If a file is refused or a sensor is listed as "not in the
recording" although you logged it, `phone_import.py FILE` shows the names it found.

## How it works

```mermaid
flowchart LR
    car["Car's computers<br/>(CAN bus)"] -- OBD-II --> elm["ELM327<br/>Bluetooth adapter"]
    elm -- "Bluetooth RFCOMM" --> bridge["Bluetooth bridge<br/>bt_bridge.py (macOS) · bt_bridge_win.py (Windows)<br/>self-healing link"]
    bridge -- "tcp://127.0.0.1:35000" --> server["obd_dashboard.py<br/>python-obd · scanner · decoder · trips"]
    server -- "HTTP + live stream" --> ui["dashboard.html<br/>127.0.0.1:8327"]
```

### The macOS Bluetooth problem (and the fix)

On Apple Silicon Macs (Sonoma and later), once any program closes a Bluetooth serial port
(`/dev/cu.OBDII`), reopening it *looks* fine but **no data ever flows again** until Bluetooth
restarts or the device is re-paired. Cheap ELM327 adapters hit this constantly.

`OBD Bridge.app` sidesteps it. It talks to the adapter's RFCOMM channel directly through Apple's
IOBluetooth framework, keeps that channel open permanently, and serves it on a local TCP port. If the
adapter goes silent, the bridge drops the Bluetooth link itself and reconnects. It has to be a
(locally built, ad-hoc signed) app because macOS only lets apps that declare Bluetooth use touch
Bluetooth. A bare Python process gets killed.

### The bridge on Windows

Windows has no such bug and needs no app bundle, so `bt_bridge_win.py` is a plain background Python
process. It opens the "Standard Serial over Bluetooth link" COM port that Windows creates when you pair
the adapter (or a direct Bluetooth socket if there is none), keeps it open, serves it on the same local
TCP port, and re-opens the link when the adapter drops or goes silent. The dashboard cannot tell the two
bridges apart.

### Getting more than standard OBD

| Layer | What's read |
|---|---|
| Standard OBD-II | Mode 01 live data (6 values per request on CAN, ~4.5× faster than one at a time), Mode 02 freeze frame, Mode 03/07/0A fault codes, Mode 06 self-test results, Mode 09 VIN / calibration / CVN / ECU name |
| Manufacturer reads | Read-only UDS `22` and KWP `21`/`1A` requests to each computer's own address: identity, build dates, private data blocks |
| Hidden data | Every private data block is re-read during the drive and correlated byte by byte against the standard values read just before and after it. A field that tracks rpm with r ≥ 0.95, using a sensible scale, *is* rpm. |

## What it found on real cars

**2015 Hyundai Creta (Gamma 1.6 MPI)**
- 6 computers answered: engine, ABS, power steering, instrument cluster, body computer, climate control.
- The body computer's build date: 24 April 2015.
- Hidden **road speed** (block `21 02`, byte 12, × 1.25) and **engine speed** (block `21 01`, bytes 7–8, × 0.25), both decoded with Hyundai's own published scalings (r = 0.99 / 0.96).
- Four neighbouring bytes in block `21 07` that each follow spark timing: very likely **spark timing per cylinder**, which standard OBD only gives as one number (r ≈ 0.76–0.85, not yet proven).

**2010 Maruti Suzuki Swift (K12M)**
- A real airflow sensor and a wideband O2 sensor: fuel use is *measured* and the actual air-fuel ratio (λ) is shown. python-obd discards the λ half of PID `01 34`; this decodes it.
- Its private blocks (`21 25`, `21 28`) turned out to be static configuration, with one switch bit found.
- It refuses standard requests on its physical address, so they always go to the broadcast address (otherwise the refusal decodes as "−23 °C").

## Safety: read only

- Never sends Mode 04 (clear codes) or any UDS service that writes, resets, unlocks, controls outputs or runs routines (`10`, `11`, `14`, `27`, `28`, `2E`, `2F`, `31`). The scanner refuses anything except `22`, `21`, `1A`, `19`, `18` and `3E`.
- No data-ID probing on ABS, airbag, steering or radar modules (brute-force scans have been reported to store ESC faults on Kia cars). Those modules only get identity and fault-code reads.
- **Parked mode:** when the car stops answering, the dashboard stops talking to the car entirely and only reads battery voltage from the adapter, so the car's computers can go to sleep. Unplug the adapter if you park for more than a few days: cheap adapters draw power continuously.

## Works with any AI assistant

Nothing here is tied to one AI. Use it with **Claude, ChatGPT, Cursor, Antigravity, Gemini, Copilot**,
or whatever you prefer:

- **Ask about your car.** While the dashboard runs, everything it knows is plain JSON on your computer:
  `http://127.0.0.1:8327/api/state` (live values, health, computers, decoded fields) and
  `http://127.0.0.1:8327/api/trips` (saved trips). Point your assistant or agent at those URLs, or paste
  the JSON, and ask things like *"Is anything wrong with my engine?"* or *"Why was my last trip's mileage low?"*
- **Extend it.** It's a small, dependency-light Python + single-HTML project. Open the folder in any AI
  coding tool and ask it to add a car profile, a new gauge, or decoding for your car's hidden data.
- **Analyse your drives.** Every value is logged to `logs/drive-*.csv` and every trip to
  `logs/<car>/trips/*.json`, ready for any AI or spreadsheet.

## Adding your car

Car profiles live in `cars/*.json`:

```json
{
 "id": "creta", "make": "Hyundai", "short": "Creta", "name": "Hyundai Creta", "variant": "1.6 Petrol",
 "year": 2015, "engine": "Gamma 1.6 MPI · 1,591 cc · 4 cylinders", "fuel_tank": "55 litres",
 "displacement_l": 1.591, "volumetric_efficiency": 0.85, "fuel_price": 103.0, "currency": "₹",
 "logo": "hyundai", "match": {"cal_prefix": "GAGS"}
}
```

`match` lets the dashboard recognise the car by VIN or ECU calibration number and switch profiles
automatically. Manufacturer definitions are in `hyundai_pids.json` and `suzuki_pids.json`; other
makes work fine with standard OBD, and for them only the engine computer is asked for identity data.

**CNG cars.** Fuel use is worked out as petrol unless the profile says otherwise. A CNG car adds a
`fuel` block, and mileage is then shown in km/kg with `fuel_price` per kg (see `cars/triber.json`):

```json
"fuel": {"name": "CNG", "unit": "kg", "air_fuel_ratio": 17.2, "grams_per_unit": 1000},
"volumetric_efficiency": 0.78, "fuel_price": 80.0
```

The car's computer cannot tell which fuel a retrofit kit is feeding, so everything is counted as the
profile's fuel. Use the fill-up calibration on the Mileage page to correct the estimate.

**The CNG check tab.** A profile with a `fuel` block named CNG, or a `"cng": {}` block, turns the
"Tune-up check" tab into "CNG check":

- **Mark the fuel.** Tap *Petrol* or *CNG* whenever the gas switch changes. Nothing on the OBD port
  says which fuel is in use, so this is the only way to keep the two apart. The mark clears when the
  engine is restarted, because kits start on petrol.
- **Petrol against CNG.** Fuel correction, idle and spark timing are compared only where both fuels
  were driven at the same engine speed and load. Fine on petrol but lean on CNG means the kit needs
  tuning; off on both means the engine side.
- **Spark timing and a CKP advancer.** The tab shows the timing the engine computer asks for on each
  fuel, and whether it pulls timing back on CNG (a sign of too much advance). It cannot show the
  advancer's own degrees: the advancer shifts the crank signal *before* the engine computer, so the
  computer's figure never includes it. Enter the advancer's switch setting (`cng.advancer_deg`) and
  the tab adds it to the computer's figure.
- **Spark plug voltage** is not available over OBD on any car. The tab shows the coil supply voltage
  and whether misfires come on CNG only, which is how a weak spark shows up.

The limits (fuel correction within 10%, idle wandering under 30 rpm, and so on) are rules of thumb
for small petrol engines, set at the top of `checkup.py`. The fuel mark is written to the drive log
as `FUEL_MODE` (1 petrol, 2 CNG, 0 not marked) and each saved trip keeps its check-up.

## Project layout

| Path | Purpose |
|---|---|
| `obd_dashboard.py` | Reader, diagnostics, module scan, decoder, trips, switch finder, parked mode, replay, HTTP API |
| `bt_bridge.py`, `bridge/` | macOS Bluetooth bridge and the source of `OBD Bridge.app` (built by `setup.sh`) |
| `bt_bridge_win.py` | Windows Bluetooth bridge |
| `setup.sh`, `start.sh`, `stop.sh` | macOS scripts |
| `setup.bat`, `start.bat`, `stop.bat` (+ `.ps1`) | Windows scripts |
| `hyundai.py` | Read-only manufacturer scanner (Hyundai and Suzuki) |
| `re_learn.py`, `re_offline.py` | Hidden-data correlation decoder |
| `trips.py` | Trip history, highlights, rebuilding trips from logs |
| `phone_import.py` | Reads drives logged by a phone OBD app (Car Scanner, Torque Pro, OBD2 Logger) so they can be imported as trips |
| `checkup.py` | CNG / tune-up check: mixture, oxygen sensor, idle, misfires, spark timing, petrol against CNG |
| `cars.py`, `cars/` | Car profiles and auto-detection |
| `dashboard.html` | The whole front end (no build step) |
| `sample_data/` | Recorded drives used by `--replay` (VIN masked, ECU serial removed) |
| `logs/` | Your own data: drive logs, trips, decoding samples (git-ignored) |

## Credits

- [python-OBD](https://github.com/brendan-w/python-OBD) for the OBD-II command set.
- Hyundai Mode 22 definitions from [gdincu/HyundaiElantraCN7_OBD2_PIDs](https://github.com/gdincu/HyundaiElantraCN7_OBD2_PIDs).
- Suzuki Swift definitions from the open [OBDb](https://github.com/OBDb/Suzuki-Swift) database.

## Author

Made by **Navyansh Kothari**: AI/ML engineer and creator of the NavyGeeks tech channel.
More projects, research and videos at **[navygeeks.in](https://www.navygeeks.in)** ·
[YouTube](https://www.youtube.com/@navygeeks) · [Instagram](https://www.instagram.com/navygeeks/) · [LinkedIn](https://www.linkedin.com/in/navyansh/)

## License

[MIT](LICENSE). The bundled manufacturer definitions come from the projects credited above, under their own terms.

<sub>Use at your own risk. Don't look at the dashboard while driving.</sub>
