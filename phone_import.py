"""
Import a drive recorded on a phone, so a trip can be reviewed without taking the laptop along.

A phone OBD app logs the drive to a CSV file. parse() turns that file into the same stream of
(time, reading, value) the live loop produces; obd_dashboard.import_phone() then runs it through
the trip computer and the engine check-up as if the dashboard had been connected during the drive.

Three layouts are read, whichever app wrote them:
  one row per reading     "SECONDS";"PID";"VALUE";"UNITS";...                Car Scanner ELM OBD2
  one column per sensor   GPS Time, Device Time, ..., Engine RPM(rpm), ...   Torque Pro and most others
                          timestamp_utc,session_elapsed_ms,rpm,speed,...     OBD2 Logger (iPhone)
  this dashboard's log    timestamp,pid,value,unit                           logs/drive-*.csv

Sensor names differ between apps, versions and phones, so they are matched on key words (RULES),
not on exact names, and mph, °F, psi and the like are converted. Only English names are known.
A recording that carries no date is dated from its file name, which is how Car Scanner names its
files (2026-12-03 08-15-22.csv). Car Scanner's SECONDS column is the time of day, counted from
midnight on the phone's clock, and the first reading comes some seconds after the time in the name.

Car Scanner logs a sensor only while the page that shows it is open, so in a real file sensors come
and go. hold() says how long each one may stand before it counts as no longer recorded.

OBD2 Logger writes no units; its figures are the standard ones (kPa, °C, km/h). On a car whose engine
computer gives intake pressure in steps of 10 kPa it writes the step count, which steps_of_10_kpa() catches.

    .venv/bin/python phone_import.py FILE.csv ...     # show what would be read; saves nothing
"""
import csv, datetime, math, re, statistics, sys, time

# What the trip review and the engine check-up use, in the order worth adding to the phone app's
# screen, and what is lost when a recording doesn't have it.
SENSORS = [
    ("RPM", "Engine RPM", "nothing can be worked out without it"),
    ("SPEED", "Vehicle speed", "no distance, and idling can't be told from driving"),
    ("COOLANT_TEMP", "Engine coolant temperature", "the check-up can't leave out the cold start"),
    ("ENGINE_LOAD", "Calculated engine load", None),
    ("INTAKE_PRESSURE", "Intake manifold pressure", "no fuel use or mileage"),
    ("INTAKE_TEMP", "Intake air temperature", "no fuel use or mileage"),
    ("TIMING_ADVANCE", "Timing advance", "no spark timing figures"),
    ("SHORT_FUEL_TRIM_1", "Short term fuel trim, bank 1", "no air-fuel mixture check"),
    ("LONG_FUEL_TRIM_1", "Long term fuel trim, bank 1", "the mixture check sees the instant correction only"),
    ("O2_B1S1", "Oxygen sensor 1 voltage, bank 1", "no oxygen sensor check"),
    ("THROTTLE_POS", "Throttle position", "no throttle chart"),
    ("RELATIVE_THROTTLE_POS", "Relative throttle position", "the throttle body check is less exact"),
    ("O2_B1S2", "Oxygen sensor 2 voltage, bank 1", None),
    ("CONTROL_MODULE_VOLTAGE", "Control module voltage", "no coil supply voltage"),
    ("FUEL_RATE", "Engine fuel rate", None),             # the engine computer's own figure: fuel use when intake pressure wasn't recorded
]
LABEL = {k: v for k, v, _ in SENSORS}
MIN_SECONDS = 30                        # shorter than this is not a drive
OWN_LOG = "this dashboard's own log"


class Unreadable(ValueError):
    """The file is not a recording this importer understands. The message is shown to the driver."""


# ---------------------------------------------------------------------------------- sensor names

def norm(s):
    """'O2 Volts Bank 1 sensor 1' and 'Oxygen sensor1 Bank1 Voltage' both become comparable words."""
    s = s.lower().replace("λ", " lambda ").replace("o2", " oxygen ")
    s = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", s)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


# (reading, rank, words that must appear, words that must not). The first rule that fits a name
# wins; when two columns fit the same reading, the lower rank is kept.
RULES = [(c, p, re.compile(i), re.compile(x) if x else None) for c, p, i, x in [
    ("RPM", 0, r"^(engine )?rpm$|^engine speed$|\bengine rpm\b", r"x 1000|average|avg|max|target|desired|idle"),
    ("SPEED", 0, r"\bvehicle speed\b|^speed obd$|^obd speed$", r"average|avg|max|gps|sensor b"),
    ("SPEED", 1, r"^speed$", None),
    ("SPEED", 5, r"^gps speed$|^speed gps$", None),                       # better than no speed at all
    ("COOLANT_TEMP", 0, r"coolant.*temp|^ect$", r"inverter|battery|\bhv\b|motor|oil"),
    ("INTAKE_TEMP", 0, r"intake air temp|^intake temp|^iat$|air intake temp", r"\bhv\b|battery|ambient"),
    ("ENGINE_LOAD", 0, r"^(calculated )?engine load( value)?$|\bcalculated (engine )?load\b", r"absolute"),
    ("ENGINE_LOAD", 1, r"^engine load\b|^load$", r"absolute"),
    ("INTAKE_PRESSURE", 0, r"intake manifold( absolute)? pressure|manifold absolute pressure|^manifold pressure$|^(intake )?map$", r"boost|turbo"),
    ("BAROMETRIC_PRESSURE", 0, r"\bbarometric\b|^baro\b", None),
    ("TIMING_ADVANCE", 0, r"timing advance|ignition timing|spark advance|ignition advance", r"injection|knock|retard|cam|valve"),
    ("SHORT_FUEL_TRIM_1", 0, r"short term.*trim|trim.*short term|^stft( b(ank)?)?( 1)?$", r"oxygen|sensor|bank 2|b 2|secondary"),
    ("LONG_FUEL_TRIM_1", 0, r"long term.*trim|trim.*long term|^ltft( b(ank)?)?( 1)?$", r"oxygen|sensor|bank 2|b 2|secondary"),
    ("RELATIVE_THROTTLE_POS", 0, r"\brel(ative)? throttle\b", None),
    ("THROTTLE_POS", 0, r"\bthrottle pos(ition)?\b|^throttle$|^tps$", r"relative|commanded|actuator|pedal|accelerator| [b-f]$|desired|target"),
    ("THROTTLE_POS", 3, r"\bthrottle pos(ition)? b$", r"relative|commanded|pedal|accelerator"),
    ("CONTROL_MODULE_VOLTAGE", 0, r"control module.*volt|volt.*control module|^ecu voltage$|^control module v$", None),
    ("ELM_VOLTAGE", 0, r"obd module voltage|voltage obd adapter|adapter voltage|^battery voltage|^obd voltage", r"hybrid|\bhv\b|block|pack"),
    ("MAF", 0, r"mass air ?flow|^maf\b", r"sensor b"),
    ("FUEL_RATE", 0, r"^(engine )?fuel rate$", None),     # not the app's own "calculated" rate: that depends on settings in the app
    ("COMMANDED_EQUIV_RATIO", 0, r"commanded equivalence|commanded air fuel|commanded lambda|equivalence ratio commanded|^afr command$|^commanded afr$", None),
]]


def reading_for(raw):
    """(reading, rank) for a sensor name as an app writes it, or None when the review has no use for it."""
    raw = raw.strip()
    if re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)+|RPM|SPEED|MAF", raw):       # this dashboard's own log already uses these names
        return raw, 0
    n = norm(raw)
    if "oxygen" in n:                                     # "O2 Volts Bank 1 sensor 2", "Oxygen sensor 1 Bank 1 Voltage"
        bank = re.search(r"\bb(?:ank)? (\d)\b", n)
        sensor = re.search(r"\bs(?:ensor)? (\d)\b", n)
        if not sensor or "trim" in n or "heater" in n:
            return None
        b, s = (bank.group(1) if bank else "1"), sensor.group(1)
        if re.search(r"lambda|equivalence", n):
            return ("O2_S1_LAMBDA", 0) if (b, s) == ("1", "1") and "commanded" not in n else None
        bare = not re.sub(r"\b(oxygen|sensor|bank|b|s|\d)\b", " ", n).split()       # "o2_b1s1" on its own is the sensor's voltage
        if (bare or re.search(r"\bvolt|\bv$", n)) and not re.search(r"wide|current", n):
            return f"O2_B{b}S{s}", 0
        return None
    for canon, rank, inc, exc in RULES:
        if inc.search(n) and not (exc and exc.search(n)):
            return canon, rank
    return None


# ---------------------------------------------------------------------------------- units

KIND = {"SPEED": "speed", "COOLANT_TEMP": "temp", "INTAKE_TEMP": "temp", "INTAKE_PRESSURE": "pressure",
        "BAROMETRIC_PRESSURE": "pressure", "MAF": "flow", "CONTROL_MODULE_VOLTAGE": "volt", "ELM_VOLTAGE": "volt"}
AS_LAMBDA = lambda v: v / 14.7 if v > 5 else v          # some apps give the mix, commanded or measured, as an air-fuel ratio, some as lambda
LITRES_PER_HOUR = {"": 1.0, "l/h": 1.0, "l/hr": 1.0, "lph": 1.0, "l/min": 60.0, "cc/min": 0.06, "ml/min": 0.06}
CONVERT = {
    ("speed", "mph"): lambda v: v * 1.609344, ("speed", "m/s"): lambda v: v * 3.6, ("speed", "meters/second"): lambda v: v * 3.6,
    ("temp", "f"): lambda v: (v - 32.0) / 1.8,
    ("pressure", "psi"): lambda v: v * 6.894757, ("pressure", "bar"): lambda v: v * 100.0, ("pressure", "inhg"): lambda v: v * 3.386389,
    ("pressure", "mbar"): lambda v: v * 0.1, ("pressure", "hpa"): lambda v: v * 0.1, ("pressure", "pa"): lambda v: v * 0.001,
    ("pressure", "mmhg"): lambda v: v * 0.133322,
    ("volt", "mv"): lambda v: v * 0.001,
    ("flow", "lb/min"): lambda v: v * 7.559873, ("flow", "kg/h"): lambda v: v / 3.6,
}
UNITS = {"rpm", "km/h", "kph", "kmh", "mph", "m/s", "meters/second", "c", "f", "%", "kpa", "psi", "bar", "inhg", "mbar", "hpa", "pa",
         "mmhg", "v", "mv", "g/s", "lb/min", "kg/h", "s", "sec", "ms", "min", "lambda", "deg", "degrees", "a", "ma", "l/h", "km", "mi",
         "m", "nm", "kw", "hp", "g", "ft", "mpg", "km/l", "l/100km", "l", "ohm", "hz", "ratio", "count", "seconds", "volts"}


def unit_key(u):
    u = (u or "").lower().replace("℃", "c").replace("℉", "f")
    return re.sub(r"[^a-z0-9/%]", "", u)


def converter(canon, unit):
    """A function that turns a value into this dashboard's unit, or None when it already is.
    The function gives None for a unit that can't be converted: that reading is then left out."""
    if canon in ("COMMANDED_EQUIV_RATIO", "O2_S1_LAMBDA"):       # Car Scanner writes the wide range sensor's "equivalence ratio" as 14.5
        return AS_LAMBDA
    if canon == "FUEL_RATE":                              # a gallon is not the same size everywhere, so a rate in gallons is not guessed at
        k = LITRES_PER_HOUR.get(unit_key(unit))
        return (lambda v: v * k) if k else (lambda v: None)
    kind = "volt" if canon.startswith("O2_B") else KIND.get(canon)
    return CONVERT.get((kind, unit_key(unit)))


PRESSURE_UNITS = {"kpa"} | {u for k, u in CONVERT if k == "pressure"}


def steps_of_10_kpa(vals):
    """Whether intake pressure readings that should be kPa are really counts of 10 kPa.
    A running engine can't pull its intake much below 15 kPa, and with the engine stopped the reading is the
    air outside, so readings that mostly sit under 13 and never pass 25 can't be kPa. Seen on a 2023 Renault
    Triber: OBD2 Logger wrote 3 to 10 where Car Scanner showed 30 to 100 kPa on the same day. The OBD standard
    lets an engine computer widen this reading's range (PID 4F), which makes each count worth up to 10 kPa,
    and an app that doesn't ask for the range writes the count as it comes."""
    return len(vals) >= 5 and statistics.median(vals) < 13.0 and max(vals) <= 25.5


def split_unit(col):
    """'Speed (OBD)(km/h)' -> ('Speed (OBD)', 'km/h'). A last bracket that isn't a unit stays in the name."""
    m = re.search(r"\s*[\(\[]([^()\[\]]*)[\)\]]\s*$", col)
    if m and (unit_key(m.group(1)) in UNITS or not re.search(r"[A-Za-z0-9]", m.group(1))):
        return col[:m.start()].strip(), m.group(1).strip()
    return col.strip(), ""


# ---------------------------------------------------------------------------------- time

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def number(s, decimal_comma=False):
    s = (s or "").strip().strip('"').replace(" ", "")
    if not s or s in "-–—":
        return None
    if decimal_comma and "," in s and "." not in s:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def local(y, mo, d, h=0, mi=0, s=0.0):
    try:
        if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31 and int(h) < 24 and int(mi) < 60 and float(s) < 61):
            return None
        return time.mktime((int(y), int(mo), int(d), int(h), int(mi), 0, 0, 0, -1)) + float(s)
    except (ValueError, OverflowError):
        return None


def stamp(s, decimal_comma=False):
    """One cell of a time column: ('abs', unix seconds), ('rel', seconds on the file's own clock) or None."""
    s = (s or "").strip().strip('"')
    v = number(s, decimal_comma)
    if v is not None:
        return ("abs", v / 1000.0) if v >= 1e11 else ("abs", v) if v >= 1e9 else ("rel", v)
    m = re.match(r"(\d{1,2})-([A-Za-z]{3})[a-z]*\.?-(\d{4})[ T](\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)", s)          # Torque: 03-Dec-2026 08:15:22.123
    if m and m.group(2).lower() in MONTHS:
        t = local(m.group(3), MONTHS[m.group(2).lower()], m.group(1), m.group(4), m.group(5), m.group(6))
        return ("abs", t) if t else None
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)\s*(Z|[+-]\d{2}:?\d{2})?$", s)
    if m:
        if m.group(7):
            try:
                return "abs", datetime.datetime.fromisoformat(s.replace(" ", "T").replace("Z", "+00:00")).timestamp()
            except ValueError:
                return None
        t = local(*m.groups()[:6])
        return ("abs", t) if t else None
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4}),?\s+(\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)\s*([AaPp][Mm])?$", s)
    if m:
        a, b, h = int(m.group(1)), int(m.group(2)), int(m.group(4))
        if m.group(7):
            h = h % 12 + (12 if m.group(7).lower() == "pm" else 0)
        mo, d = (b, a) if a > 12 else (a, b)              # month first unless that is impossible
        t = local(m.group(3), mo, d, h, m.group(5), m.group(6))
        return ("abs", t) if t else None
    m = re.match(r"(\d{1,2}):(\d{2}):(\d{2}(?:\.\d+)?)$", s)                # clock time only: seconds since midnight
    if m:
        return "rel", int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return None


def name_time(name):
    """When a recording started, from its file name: (unix, has a time of day) or None."""
    n = name or ""
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})[ _T](\d{2})[-.:_](\d{2})[-.:_](\d{2})", n)          # Car Scanner: 2026-12-03 08-15-22
    if m:
        t = local(*m.groups())
        return (t, True) if t else None
    m = re.search(r"(20\d{2})-([A-Za-z]{3})-(\d{2})_(\d{2})-(\d{2})-(\d{2})", n)                 # Torque: trackLog-2026-Dec-03_08-15-22
    if m and m.group(2).lower() in MONTHS:
        t = local(m.group(1), MONTHS[m.group(2).lower()], *m.groups()[2:])
        return (t, True) if t else None
    m = re.search(r"(20\d{2})(\d{2})(\d{2})[-_ T]?(\d{2})(\d{2})(\d{2})", n)
    if m:
        t = local(*m.groups())
        return (t, True) if t else None
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", n) or re.search(r"(20\d{2})(\d{2})(\d{2})", n)
    if m:
        t = local(*m.groups())
        return (t, False) if t else None
    return None


# ---------------------------------------------------------------------------------- reading a file

PID_COLS, VAL_COLS, UNIT_COLS = ("pid", "sensor", "name", "parameter", "signal"), ("value", "val"), ("units", "unit")
TIME_COLS = ("device time", "time", "timestamp", "date time", "datetime", "date", "seconds", "time s", "time sec", "time seconds",
             "elapsed", "elapsed time", "time ms", "timestamp ms", "gps time")
SKIP_COLS = re.compile(r"^(gps time|device time|time|timestamp.*|date|longitude|longtitude|latitude|altitude|bearing|gps .*|g x|g y|g z|g calibrated|"
                       r"horizontal dilution of precision|seconds|pid|value|units?|session .*|profile id|vehicle slug)$")


def parse(text, name="", modified=None, now=None):
    """Read one recording. Returns {"name", "app", "events": [(t, reading, value)], "start", "end", "sensors": {reading:
    {"n", "from", "unit"}}, "ignored": [names], "warnings": [text]}; raises Unreadable with a message for the driver."""
    lines = [l for l in text.lstrip("﻿").replace("\x00", "").splitlines() if l.strip()]
    notes = [l for l in lines[:30] if l.lstrip().startswith("#")]
    lines = [l for l in lines if not l.lstrip().startswith("#")]
    if len(lines) < 3:
        raise Unreadable("The file is empty.")
    delim = max(";,\t|", key=lambda d: sum(l.count(d) for l in lines[:20]))
    if not lines[0].count(delim):
        raise Unreadable("This is not a CSV recording: the first line has no columns.")
    comma = delim != ","                                  # only then can a comma be a decimal point
    rows = [[c.strip() for c in r] for r in csv.reader(lines, delimiter=delim, skipinitialspace=True)]
    head, rows = rows[0], rows[1:]
    hn = [norm(split_unit(c)[0]) for c in head]
    find = lambda names: next((hn.index(n) for n in names if n in hn), None)
    ip, iv = find(PID_COLS), find(VAL_COLS)
    events, sensors, ignored, warnings, dated = [], {}, [], [], True
    stamps = []                                           # the time cell of each event, as stamp() read it

    if ip is not None and iv is not None:                 # ---- one row per reading
        it, iu = find(TIME_COLS), find(UNIT_COLS)
        if it is None:
            raise Unreadable("The file has no time column, so the readings can't be put in order.")
        own = hn[:4] == ["timestamp", "pid", "value", "unit"]
        app = OWN_LOG if own else "Car Scanner" if hn[it] == "seconds" and delim == ";" else "a phone app"
        names = {}                                        # name as written -> reading
        for r in rows:
            if len(r) > max(ip, iv, it) and r[ip] not in names:
                names[r[ip]] = reading_for(r[ip])
        best = {}                                         # reading -> the best-ranked name for it
        for raw, hit in names.items():
            if hit and (hit[0] not in best or hit[1] < best[hit[0]][1]):
                best[hit[0]] = (raw, hit[1])
        use = {raw: canon for canon, (raw, _) in best.items()}
        ignored = [raw for raw in names if raw not in use]
        for r in rows:
            if len(r) <= max(ip, iv, it) or r[ip] not in use:
                continue
            canon, v, st = use[r[ip]], number(r[iv], comma), stamp(r[it], comma)
            if v is None or st is None:
                continue
            unit = r[iu] if iu is not None and len(r) > iu else ""
            conv = converter(canon, unit)
            if conv:
                v = conv(v)
                if v is None:
                    continue
            s = sensors.setdefault(canon, {"n": 0, "from": r[ip], "unit": unit})
            s["n"] += 1
            events.append((canon, v))
            stamps.append(st)
    else:                                                 # ---- one column per sensor
        cols, it = {}, None

        def columns(h):
            hn2 = [norm(split_unit(c)[0]) for c in h]
            t = next((hn2.index(n) for n in TIME_COLS if n in hn2), None)
            if t is None:
                t = next((i for i, n in enumerate(hn2) if n.startswith("time")), None)
            best = {}
            for i, c in enumerate(h):
                raw, unit = split_unit(c)
                hit = None if i == t or SKIP_COLS.match(hn2[i]) and hn2[i] not in ("gps speed",) else reading_for(raw)
                if hit and (hit[0] not in best or hit[1] < best[hit[0]][1]):
                    best[hit[0]] = (i, hit[1], raw, unit)
            return {i: (canon, raw, unit, converter(canon, unit)) for canon, (i, _, raw, unit) in best.items()}, t, hn2

        cols, it, hn = columns(head)
        if not cols:
            raise Unreadable("This doesn't look like a recording from an OBD app. Its columns are: " + ", ".join([c for c in head if c][:8]) + ".")
        if it is None:
            raise Unreadable("The file has no time column, so the readings can't be put in order.")
        app = "Torque" if "device time" in hn or "gps time" in hn else "OBD2 Logger" if "session elapsed ms" in hn else "a phone app"
        used = {i for i in cols}
        ignored = [split_unit(c)[0] for i, c in enumerate(head) if c and i not in used and i != it and not SKIP_COLS.match(hn[i])]
        first = head[it].lower()
        millis = unit_key(split_unit(head[it])[1]) == "ms" or hn[it].endswith(" ms")       # "Time (ms)": a count of milliseconds
        for r in rows:
            if len(r) > it and r[it].lower() == first:    # Torque writes the header again when logging restarts
                cols, it2, _ = columns(r)
                it = it if it2 is None else it2
                continue
            if len(r) <= it:
                continue
            st = stamp(r[it], comma)
            if st is None:
                continue
            if millis and st[0] == "rel":
                st = ("rel", st[1] / 1000.0)
            for i, (canon, raw, unit, conv) in cols.items():
                v = number(r[i], comma) if i < len(r) else None
                if v is not None and conv:
                    v = conv(v)
                if v is None:
                    continue
                s = sensors.setdefault(canon, {"n": 0, "from": raw, "unit": unit})
                s["n"] += 1
                events.append((canon, v))
                stamps.append(st)

    if not events:
        seen = ", ".join([c for c in head if c][:8])
        raise Unreadable(f"No sensor readings were recognised. The file's columns are: {seen}.")
    if not (sensors.get("RPM", {}).get("n", 0) >= 5 or sensors.get("SPEED", {}).get("n", 0) >= 5):
        raise Unreadable("The recording has neither engine RPM nor vehicle speed, so there is no drive to review. "
                         "Add those to the screen in the phone app before recording.")

    # ---- put a real date and time on every reading
    if all(k == "abs" for k, _ in stamps):
        times = [t for _, t in stamps]
    else:
        rel, add, prev = [], 0.0, None
        for _, t in stamps:                               # a clock that passes midnight starts again from zero
            if prev is not None and t < prev - 43200:
                add += 86400.0
            prev = t
            rel.append(t + add)
        span = max(rel) - min(rel)
        base = None
        for l in notes:                                   # "# StartTime = 03/18/2026 08:29:38 AM"
            m = re.search(r"start\s*time\s*[=:]\s*(.+)$", l, re.I)
            st = stamp(m.group(1)) if m else None
            if st and st[0] == "abs":
                base = st[1] - rel[0]
        nt = name_time(name)
        if base is None and nt:
            lt = time.localtime(nt[0])
            midnight = nt[0] - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)
            late = rel[0] - (nt[0] - midnight)            # how long after the time in the name the first reading came
            if nt[1] and -5 <= late <= 900:               # Car Scanner: the clock is the time of day, the name is when recording was switched on
                base = midnight
            else:
                base = nt[0] - (rel[0] if nt[1] else 0.0)     # a date only: the file's clock is taken as the time of day
                if not nt[1] and not 0 <= min(rel) < 86400:
                    base = nt[0] - min(rel)
        if base is None:
            end = modified if modified else (now or time.time())
            base, dated = end - span - min(rel), False
            warnings.append("The file doesn't say when it was recorded, so the trip is dated by when the file was saved. "
                            "Keep the name the phone app gives the file and the real date is used.")
        times = [base + t for t in rel]
    order = sorted(range(len(events)), key=times.__getitem__)
    events = [(times[i], events[i][0], events[i][1]) for i in order]
    start, end = events[0][0], events[-1][0]
    if end - start < MIN_SECONDS:
        raise Unreadable(f"The recording is only {end - start:.0f} seconds long.")
    if end > (now or time.time()) + 86400:
        warnings.append("The recording is dated in the future. Check the date in the file's name.")
    for canon, s in sensors.items():
        if canon in ("COOLANT_TEMP", "INTAKE_TEMP") and not unit_key(s["unit"]):
            vals = [v for _, c, v in events if c == canon]
            if vals and max(vals) > 150:                  # no unit given and far too hot for °C
                warnings.append(f"{LABEL[canon]} reads up to {max(vals):.0f} with no unit given. If the app is set to °F, switch it to °C and record again.")
    s = sensors.get("INTAKE_PRESSURE")
    if s and (app == "OBD2 Logger" or unit_key(s["unit"]) in PRESSURE_UNITS):       # the unit must be known: with none given, a 4 could be psi
        vals = [v for _, c, v in events if c == "INTAKE_PRESSURE"]
        if steps_of_10_kpa(vals):
            events = [(t, c, v * 10.0 if c == "INTAKE_PRESSURE" else v) for t, c, v in events]
            warnings.append(f"Intake manifold pressure mostly reads {statistics.median(vals):g} in this file, lower than a running engine can go in kPa. "
                            "This car's engine computer gives it in steps of 10 kPa, so every reading was multiplied by 10. "
                            "The pressure, and the fuel use worked out from it, move in coarse steps because of that.")
    return {"name": name, "app": app, "events": events, "start": start, "end": end, "sensors": sensors,
            "ignored": ignored, "warnings": warnings, "dated": dated}


def pace(rec, reading="RPM"):
    """Typical seconds between two readings of one sensor: how fast the phone app was polling."""
    ts = [t for t, c, _ in rec["events"] if c == reading]
    gaps = [b - a for a, b in zip(ts, ts[1:]) if 0 < b - a < 60]
    return statistics.median(gaps) if gaps else None


def hold(rec):
    """{reading: seconds its last value may stand}. A sensor silent for longer was no longer being recorded
    (the driver turned to another page in the app), so its last value says nothing about the engine now."""
    if rec["app"] == OWN_LOG:                             # it writes the slow readings rarely, and each stands until the next
        return {c: math.inf for c in rec["sensors"]}
    return {c: max(10.0, 5.0 * (pace(rec, c) or 0.0)) for c in rec["sensors"]}


def coverage(rec):
    """{reading: seconds of the recording it was being recorded for}."""
    limit, last, out = hold(rec), {}, {}
    for t, c, _ in rec["events"]:
        if c in last and t - last[c] <= limit.get(c, 10.0):
            out[c] = out.get(c, 0.0) + t - last[c]
        last[c] = t
    return out


def describe(rec):
    """What was found in a recording, in words for the driver."""
    have = rec["sensors"]
    missing = [{"name": label, "lost": lost} for key, label, lost in SENSORS if key not in have and lost
               and not (key == "CONTROL_MODULE_VOLTAGE" and "ELM_VOLTAGE" in have)        # the adapter's own voltage stands in
               and not (key in ("INTAKE_PRESSURE", "INTAKE_TEMP") and "FUEL_RATE" in have)]      # fuel use then comes from the engine computer's own figure
    if "ENGINE_LOAD" not in have and "INTAKE_PRESSURE" not in have:
        missing.append({"name": "Calculated engine load", "lost": "idling, cruising and hard pulls can't be told apart, so the check-up stays empty"})
    p = pace(rec) or pace(rec, "SPEED")
    warnings = list(rec["warnings"])
    cov = coverage(rec)
    whole = max(cov.values(), default=0.0)
    part = [f"{LABEL[c]} ({cov.get(c, 0.0) / 60:.0f} of {whole / 60:.0f} min)" for c, _, _ in SENSORS if c in have and cov.get(c, 0.0) < 0.8 * whole]
    if part and rec["app"] != OWN_LOG:
        warnings.append("Recorded for only part of the drive: " + ", ".join(part) + ". "
                        + ("Car Scanner logs a sensor only while the page that shows it is open. Put every sensor on one page and keep that page open for the whole drive."
                           if rec["app"] == "Car Scanner" else "The app stopped logging them for a while."))
    if p and p > 2.5 and rec["app"] == "OBD2 Logger":     # it reads everything the car has: there is nothing to take off a screen
        warnings.append(f"OBD2 Logger reads every sensor the car has, one after another, so each one came round once every {p:.1f} seconds. "
                        "The check-up works at that pace. Two things suffer: how fast the oxygen sensor flips can't be counted, "
                        "and the figures for hard pulls need a longer drive to fill in.")
    elif p and p > 2.5:
        warnings.append(f"The phone read each sensor only once every {p:.1f} seconds. With fewer sensors on the app's screen each one is read more often, "
                        "which the oxygen sensor and hard-pull checks need.")
    return {"name": rec["name"], "ok": True, "app": rec["app"], "started": rec["start"], "seconds": round(rec["end"] - rec["start"]),
            "every_s": round(p, 1) if p else None,
            "found": [label for key, label, _ in SENSORS if key in have],
            "missing": missing, "ignored": rec["ignored"][:40], "warnings": warnings}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    try:
        sys.stdout.reconfigure(errors="replace")          # a Windows console that can't show ℃ prints ? instead of stopping
    except (AttributeError, ValueError):
        pass
    for path in sys.argv[1:]:
        import os
        with open(path, "rb") as f:
            raw = f.read()
        txt = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
        try:
            rec = parse(txt, os.path.basename(path), os.path.getmtime(path))
        except Unreadable as e:
            print(f"{path}: cannot be imported. {e}")
            continue
        d = describe(rec)
        print(f"{path}\n  written by      {d['app']}\n  starts          {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rec['start']))}"
              f"\n  lasts           {d['seconds'] // 60} min {d['seconds'] % 60} s\n  one reading per {d['every_s']} s (engine RPM)")
        for key, s in rec["sensors"].items():
            print(f"  {key:24} {s['n']:6} readings   from \"{s['from']}\" {('[' + s['unit'] + ']') if s['unit'] else ''}")
        for m in d["missing"]:
            print(f"  not recorded: {m['name']} ({m['lost']})")
        if rec["ignored"]:
            print("  not used:", ", ".join(rec["ignored"][:40]))
        for w in d["warnings"]:
            print("  note:", w)
