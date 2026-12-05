"""
Engine check-up: how well is the engine burning its fuel, and what is holding it back?

The live loop hands every new set of readings to Checkup.update(). It sorts them by what the car
was doing (idling, cruising, pulling hard) and, on a car with a CNG kit, by the fuel the driver
says it is running on. report() turns that into plain-language checks:

  mixture   fuel trims: how much fuel the engine computer has to add or take away
  oxygen    is the front oxygen sensor still swinging between lean and rich
  idle      idle steadiness and how far the throttle must open to hold it (dirty throttle body)
  misfire   per-cylinder misfire counters (Mode 06) and misfire fault codes
  spark     what a weak spark causes; the plug voltage itself is not available over OBD
  timing    the spark timing the engine computer asks for, petrol against CNG

Two things no OBD reader can see, and this file does not pretend to:
  * the fuel in use. A retrofit CNG kit sits between the engine computer and the injectors, so
    the computer always believes it is running on petrol. The driver marks the fuel.
  * a CKP (crank sensor) timing advancer. It shifts the crank signal before the engine computer
    reads it, so the computer's own timing figure does not include the shift.

The limits below are rules of thumb for small naturally aspirated petrol engines, not values
measured on any one car.
"""
import re, statistics, time

MODES = ("petrol", "cng", "unmarked")
MODE_LABEL = {"petrol": "Petrol", "cng": "CNG", "unmarked": "Not marked", "all": "All driving"}
MODE_CODE = {None: 0, "petrol": 1, "cng": 2}            # how the fuel mark is written to the CSV log and trip series
CODE_MODE = {1: "petrol", 2: "cng"}
BANDS = ("idle", "cruise", "pull")
BAND_LABEL = {"idle": "Idling", "cruise": "Cruising", "pull": "Pulling hard"}
BAND_WHILE = {"idle": "at idle", "cruise": "while cruising", "pull": "on hard pulls"}
RANK = {"bad": 3, "watch": 2, "good": 1}

WARM_C = 70.0                           # the checks start once the coolant is this warm
SETTLE_S = 10.0                         # readings ignored for this long after the fuel is switched
FRESH_S = 4.0                           # a fast reading older than this no longer belongs to the current rpm / load
# What a phone recording must hold for each check, by the name the phone app gives it: any one of the
# readings will do. Every check also needs engine load or intake pressure, to tell idling from cruising.
RECORD = {"mixture": (("SHORT_FUEL_TRIM_1", "O2_S1_LAMBDA"), "Short term fuel trim"),
          "oxygen": (("O2_B1S1", "O2_S1_LAMBDA"), "Oxygen sensor 1 voltage (or its Wide Range Equivalence ratio)"),
          "idle": ((), None),
          "spark": (("CONTROL_MODULE_VOLTAGE", "ELM_VOLTAGE"), "Control module voltage"),
          "timing": (("TIMING_ADVANCE",), "Timing advance")}
LOAD_READINGS = ("ENGINE_LOAD", "INTAKE_PRESSURE")
SLOW_S = 40.0                           # coolant, learned trim, voltage: only polled every few cycles
TRIM_OK, TRIM_BAD = 10.0, 20.0          # % total fuel correction
IDLE_SD_OK, IDLE_SD_BAD = 30.0, 60.0    # rpm the idle wanders within a 15 s stretch
IDLE_THR_OK, IDLE_THR_BAD = 6.0, 9.0    # % throttle opening above closed needed to idle
VOLT_LOW = 13.0                         # V with the engine running
TIMING_DIFF = 3.0                       # ° between fuels before it counts as a real difference
LEAN_ON_PULL = 0.8                      # front sensor lean this share of a hard pull = starving
MIN_CELL, MIN_MATCHED = 5, 25           # samples per rpm/load cell, and in total, for a like-for-like comparison
NEED = {"idle": 15, "cruise": 30, "pull": 12}       # samples before a band's average is shown


class Acc:
    """Running count, mean and range of one reading."""
    __slots__ = ("n", "s", "lo", "hi")

    def __init__(self):
        self.n, self.s, self.lo, self.hi = 0, 0.0, None, None

    def add(self, v):
        self.n += 1
        self.s += v
        self.lo = v if self.lo is None else min(self.lo, v)
        self.hi = v if self.hi is None else max(self.hi, v)

    def merge(self, o):
        if o.n:
            self.n += o.n
            self.s += o.s
            self.lo = o.lo if self.lo is None else min(self.lo, o.lo)
            self.hi = o.hi if self.hi is None else max(self.hi, o.hi)
        return self

    @property
    def mean(self):
        return self.s / self.n if self.n else None


class Swing:
    """A narrowband oxygen sensor's voltage: where it spends its time, and how often it crosses the middle.
    The spread works at any sampling rate; the crossing count only means something above ~1.5 readings/s."""

    def __init__(self):
        self.hist, self.acc = [0] * 13, Acc()             # 0.1 V bins, 0 .. 1.2+
        self.cross, self.span, self.pairs, self.last = 0, 0.0, 0, None

    def add(self, t, v):
        self.hist[min(12, max(0, int(v * 10)))] += 1
        self.acc.add(v)
        rich = v >= 0.45
        if self.last and 0 < t - self.last[0] <= 1.5:
            self.span += t - self.last[0]
            self.pairs += 1
            self.cross += rich != self.last[1]
        self.last = (t, rich)

    def merge(self, o):
        self.hist = [a + b for a, b in zip(self.hist, o.hist)]
        self.acc.merge(o.acc)
        self.cross, self.span, self.pairs = self.cross + o.cross, self.span + o.span, self.pairs + o.pairs
        return self

    @property
    def n(self):
        return self.acc.n

    def share(self, lo, hi):
        return sum(self.hist[lo:hi]) / self.n if self.n else 0.0

    lean = property(lambda self: self.share(0, 3))        # below 0.3 V
    rich = property(lambda self: self.share(6, 13))       # 0.6 V and above

    def pct(self, q):
        target, seen = q * self.n, 0
        for i, h in enumerate(self.hist):
            if h and seen + h >= target:
                return (i + (target - seen) / h) / 10.0
            seen += h
        return None


def signed(x, unit="", nd=0):
    if x is None:
        return "—"
    r = round(x, nd)
    return ("+" if r > 0 else "−" if r < 0 else "") + f"{abs(r):.{nd}f}" + unit


def plain(x, unit="", nd=0):
    return "—" if x is None else f"{x:.{nd}f}{unit}"


def worst(states):
    states = [s for s in states if s in RANK]
    return max(states, key=RANK.get) if states else None


class Checkup:
    def __init__(self, profile=None, fuel_mode=None):
        p = profile or {}
        kit = p.get("cng") or {}
        self.bifuel = bool(kit) or str((p.get("fuel") or {}).get("name", "")).upper() == "CNG"
        try:
            self.advancer = float(kit["advancer_deg"])
        except (KeyError, TypeError, ValueError):
            self.advancer = None
        self.mode = fuel_mode if fuel_mode in ("petrol", "cng") else None
        self.mode_t = None
        self.settle_until = 0.0
        self.cells = {m: {} for m in MODES}               # mode -> (band, rpm bin, load bin) -> reading -> Acc
        self.o2 = {m: {b: {} for b in BANDS} for m in MODES}      # mode -> band -> "front" / "rear" -> Swing
        self.idle_sd = {m: [] for m in MODES}             # rpm spread of each 15 s stretch of idling
        self.idle_rpm = {m: Acc() for m in MODES}
        self.secs = {m: dict.fromkeys(BANDS, 0.0) for m in MODES}
        self.cold_s = 0.0
        self.mis = {m: 0.0 for m in MODES}                # misfires counted while on each fuel
        self.car = {}                                     # latest fault codes and Mode 06 results
        self.m06_t, self.m06_prev, self.swapped = None, None, False
        self.seen = {}                                    # reading -> timestamp already counted
        self.have = set()                                 # mixture readings this car has sent at least once
        self.got = set()                                  # every reading a check depends on that has come in at least once
        self.spell_t0, self.blk = None, []
        self.t_last = self.stop_t = None
        self.coolant, self.running = None, False
        self.fresh = FRESH_S                              # raised for a recording from a slower reader (phone_import)
        self.imported = False                             # fed from a recording: live readings only, no fault codes or misfire counters
        self.app = None                                   # the phone app that made the recording, as phone_import names it
        self._rep, self._rep_t = None, 0.0

    # ------------------------------------------------------------------ collecting

    def set_fuel(self, mode, now=None):
        mode = mode if mode in ("petrol", "cng") else None
        if mode != self.mode:
            self.mode, self.mode_t = mode, now or time.time()
            self.settle_until = self.mode_t + SETTLE_S
            self.swapped = True                           # misfires counted across the switch belong to neither fuel
            self._idle_break()
            self._rep = None

    def set_advancer(self, deg):
        self.advancer = deg
        self._rep = None

    def update(self, live, car=None, now=None):
        now = now or time.time()
        if car is not None:
            self.car = car
        dt = 0.0 if self.t_last is None else min(max(now - self.t_last, 0.0), 3.0 if self.fresh <= FRESH_S else self.fresh)
        self.t_last = now
        self._misfires()

        def val(name, max_age=self.fresh):
            r = live.get(name)
            if not r or r.get("value") is None or now - (r.get("t") or 0) > max_age:
                return None
            return r["value"]

        def new(name, max_age=self.fresh):
            """A reading that has not been counted yet (the same value is seen on many passes)."""
            r = live.get(name)
            if not r or r.get("value") is None:
                return None
            t = r.get("t") or 0
            if now - t > max_age or self.seen.get(name) == t:
                return None
            self.seen[name] = t
            return r["value"]

        self.have.update(k for k in ("SHORT_FUEL_TRIM_1", "O2_B1S1", "O2_S1_LAMBDA") if (live.get(k) or {}).get("value") is not None)
        self.got.update(k for names, _ in RECORD.values() for k in names + LOAD_READINGS if (live.get(k) or {}).get("value") is not None)
        rpm = val("RPM")
        self.running = rpm is not None and rpm >= 400
        if rpm is not None and not self.running:
            self.stop_t = self.stop_t or now
        elif self.running:
            if self.stop_t is not None and now - self.stop_t >= 3:
                self.set_fuel(None, now)                  # engine restarted: a CNG kit starts on petrol again
            self.stop_t = None
        cool = val("COOLANT_TEMP", SLOW_S)
        self.coolant = cool
        if not self.running:
            return self._idle_break()
        if cool is not None and cool < WARM_C:
            self.cold_s += dt
            return self._idle_break()
        if now < self.settle_until:
            return self._idle_break()
        load, mapk = val("ENGINE_LOAD"), val("INTAKE_PRESSURE")
        band, key = self._where(rpm, val("SPEED"), load, mapk)
        if band is None:
            return self._idle_break()
        m = self.mode or "unmarked"
        self.secs[m][band] += dt
        cell = self.cells[m].setdefault(key, {})

        def put(name, v):
            if v is not None:
                a = cell.get(name)
                if a is None:
                    a = cell[name] = Acc()
                a.add(v)

        put("TIMING", new("TIMING_ADVANCE"))
        st = new("SHORT_FUEL_TRIM_1")
        if st is not None:                                # total correction = instant + learned
            lt = val("LONG_FUEL_TRIM_1", SLOW_S)
            put("TRIM", st + (lt or 0.0))
        put("MAP", new("INTAKE_PRESSURE"))
        put("THR", new("THROTTLE_POS"))
        put("RTHR", new("RELATIVE_THROTTLE_POS"))
        volt = new("CONTROL_MODULE_VOLTAGE", SLOW_S)
        put("VOLT", volt if volt is not None else new("ELM_VOLTAGE", SLOW_S))
        lam = new("O2_S1_LAMBDA")
        if lam is not None:                               # wideband sensor: measured mix against the target
            put("LAMERR", (lam / (val("COMMANDED_EQUIV_RATIO", SLOW_S) or 1.0) - 1.0) * 100.0)
        for name, sensor in (("O2_B1S1", "front"), ("O2_B1S2", "rear")):
            v = new(name)
            if v is not None:
                sw = self.o2[m][band].get(sensor)
                if sw is None:
                    sw = self.o2[m][band][sensor] = Swing()
                sw.add(live[name]["t"], v)
        r = new("RPM")
        if band != "idle":
            self._idle_break()
        elif r is not None:
            self._idle_sample(m, live["RPM"]["t"], r)

    @staticmethod
    def _where(rpm, spd, load, mapk):
        """What the car is doing, and the rpm / load cell it is in. Coasting with the fuel cut off and
        revving at a standstill belong to no band."""
        if spd is None:
            return None, None
        if load is not None:
            x, lo, hi = load, 15.0, 70.0
        elif mapk is not None:                            # no load reading: intake pressure stands in for it
            x, lo, hi = mapk, 25.0, 85.0
        else:
            return None, None
        if spd < 2:
            band = "idle" if rpm < 1300 else None
        elif x < lo:
            band = None
        else:
            band = "pull" if x >= hi else "cruise"
        return band, (band, int(rpm // 250), int(min(max(x, 0.0), 119.0) // 10))

    def _idle_sample(self, m, t, rpm):
        """Idle steadiness is measured over 15 s stretches, so a change of idle speed (A/C, fan) between
        stretches doesn't count as wandering. The first seconds after stopping are still settling."""
        if self.spell_t0 is None or (self.blk and t - self.blk[-1][0] > (3 if self.fresh <= FRESH_S else self.fresh)):
            self._idle_break()
            self.spell_t0 = t
        if t - self.spell_t0 < 4:
            return
        self.blk.append((t, rpm, m))
        span = t - self.blk[0][0]
        if (span >= 15 and len(self.blk) >= 8) or span >= 40:      # a slow adapter needs a longer stretch for enough readings
            self._idle_close()

    def _idle_close(self):
        b, self.blk = self.blk, []
        if len(b) >= 6 and b[-1][0] - b[0][0] >= 10:
            vals = [x[1] for x in b]
            self.idle_sd[b[0][2]].append(statistics.pstdev(vals))
            self.idle_rpm[b[0][2]].add(sum(vals) / len(vals))
            del self.idle_sd[b[0][2]][:-400]

    def _idle_break(self):
        if self.blk:
            self._idle_close()
        self.spell_t0 = None

    def _misfire_cyls(self):
        out = []
        for mon in self.car.get("mode06") or []:
            m = re.match(r"MISFIRE_CYLINDER_(\d+)$", mon.get("monitor", ""))
            if not m:
                continue
            t = {x.get("tid"): x for x in mon.get("tests", [])}
            out.append({"n": int(m.group(1)), "now": (t.get(0x0C) or {}).get("value"),
                        "avg": (t.get(0x0B) or {}).get("value"), "pass": all(x.get("passed") for x in mon.get("tests", []))})
        return sorted(out, key=lambda x: x["n"])

    def _misfires(self):
        """The engine computer's per-cylinder counters only go up, so the rise between two reads is
        what happened on the fuel in use in between."""
        t = self.car.get("mode06_t")
        if not t or t == self.m06_t:
            return
        cur = {c["n"]: c["now"] for c in self._misfire_cyls() if c["now"] is not None}
        if self.m06_prev is not None:
            rise = sum(max(0.0, v - self.m06_prev.get(n, v)) for n, v in cur.items())
            self.mis["unmarked" if self.swapped else (self.mode or "unmarked")] += rise
        self.m06_t, self.m06_prev, self.swapped = t, cur, False

    # ------------------------------------------------------------------ reading the result

    def _modes(self, view):
        return MODES if view == "all" else (view,)

    def _acc(self, view, bands, name):
        out = Acc()
        for m in self._modes(view):
            for key, cell in self.cells[m].items():
                if key[0] in bands and name in cell:
                    out.merge(cell[name])
        return out

    def _swing(self, view, bands, sensor):
        out = Swing()
        for m in self._modes(view):
            for b in bands:
                if sensor in self.o2[m][b]:
                    out.merge(self.o2[m][b][sensor])
        return out

    def _views(self):
        """Columns to show: one per fuel once the driver has marked any, otherwise everything together."""
        if self.bifuel:
            have = [m for m in MODES if sum(self.secs[m].values()) >= 5]
            if any(m != "unmarked" for m in have):
                return have
        return ["all"]

    def _codes(self, pattern):
        out = []
        d = self.car.get("dtcs") or {}
        for kind in ("stored", "pending", "permanent"):
            for c in d.get(kind) or []:
                code = c[0] if isinstance(c, (list, tuple)) else str(c)
                if re.fullmatch(pattern, code) and code not in out:
                    out.append(code)
        return out

    def _matched(self, band, name):
        """Petrol against CNG using only the rpm / load cells driven on both, so the two fuels are
        compared in the same driving. Returns (petrol, cng, cng - petrol)."""
        w = sp = sc = 0.0
        for key, cell in self.cells["petrol"].items():
            other = self.cells["cng"].get(key)
            if key[0] != band or not other or name not in cell or name not in other:
                continue
            a, b = cell[name], other[name]
            if a.n < MIN_CELL or b.n < MIN_CELL:
                continue
            k = min(a.n, b.n)
            w, sp, sc = w + k, sp + k * a.mean, sc + k * b.mean
        if w >= MIN_MATCHED:
            return sp / w, sc / w, (sc - sp) / w
        p, c = self._acc("petrol", (band,), name), self._acc("cng", (band,), name)
        return (p.mean if p.n >= MIN_MATCHED else None), (c.mean if c.n >= MIN_MATCHED else None), None

    # ---- mixture

    def _mixture(self, views):
        c = {"id": "mixture", "title": "Air-fuel mixture", "cols": [MODE_LABEL[v] for v in views], "rows": []}
        trims, pulls, wide, found = {b: [] for b in BANDS}, [], [], {}
        seen_any = False
        for v in views:
            f = found[v] = {"state": None, "worst": None, "band": None, "starving": False}
            for b in BANDS:
                a = self._acc(v, (b,), "TRIM")
                seen_any |= a.n > 0
                x = a.mean if a.n >= NEED[b] else None
                trims[b].append(x)
                if x is not None and (f["worst"] is None or abs(x) > abs(f["worst"])):
                    f["worst"], f["band"] = x, b
            sw = self._swing(v, ("pull",), "front")
            seen_any |= sw.n > 0
            if sw.n >= NEED["pull"]:
                f["starving"] = sw.lean >= LEAN_ON_PULL
                pulls.append(f"rich {sw.rich:.0%} · lean {sw.lean:.0%}")
            else:
                pulls.append("—")
            le = self._acc(v, ("idle", "cruise"), "LAMERR")
            seen_any |= le.n > 0
            wide.append(le.mean if le.n >= NEED["cruise"] else None)
            if f["worst"] is not None:
                w = abs(f["worst"])
                f["state"] = "good" if w <= TRIM_OK else "watch" if w <= TRIM_BAD else "bad"
            if f["starving"]:
                f["state"] = "bad" if f["state"] == "bad" else "watch"
        names = {"idle": "Fuel correction at idle", "cruise": "Fuel correction while cruising", "pull": "Fuel correction on hard pulls"}
        for b in BANDS:
            c["rows"].append({"k": names[b], "vals": [signed(x, "%") for x in trims[b]], "trim": [None if x is None else round(x, 1) for x in trims[b]]})
        if any(p != "—" for p in pulls):
            c["rows"].append({"k": "Front oxygen sensor on hard pulls", "vals": pulls})
        if any(x is not None for x in wide):
            c["rows"].append({"k": "Measured mix against the target", "vals": [("—" if x is None else f"{abs(x):.0f}% {'lean' if x > 0 else 'rich'}") for x in wide]})

        judged = {v: f for v, f in found.items() if f["state"]}
        c["state"] = worst(f["state"] for f in judged.values()) or ("wait" if seen_any or self.have or sum(self._secs_all().values()) < 90 else "na")
        if c["state"] == "na":
            c["head"] = "This car doesn't share its fuel corrections"
            c["detail"] = "No fuel trim or oxygen sensor reading came back over standard OBD, so the mixture can't be judged here."
            return c
        if c["state"] == "wait":
            c["head"] = "Collecting"
            c["detail"] = "Needs about a minute of warm idling and a few minutes of steady driving."
            return c
        if c["state"] == "good":
            both = self.bifuel and judged.get("petrol") and judged.get("cng")
            most = max(abs(f["worst"]) for f in judged.values() if f["worst"] is not None)
            c["head"] = "Mixture is right" + (" on both fuels" if both else "")
            c["detail"] = f"The engine computer is correcting the fuel by {most:.0f}% at most. Anything up to {TRIM_OK:.0f}% either way is normal."
            return c
        v = max(judged, key=lambda k: (RANK[judged[k]["state"]], abs(judged[k]["worst"] or 0)))
        f, on = judged[v], ("" if v == "all" else " on " + ("unmarked driving" if v == "unmarked" else MODE_LABEL[v]))
        lean = f["starving"] or (f["worst"] or 0) > 0
        if f["worst"] is not None and abs(f["worst"]) > TRIM_OK:
            c["head"] = (f"Running {'lean' if f['worst'] > 0 else 'rich'}{on}: the engine computer is "
                         f"{'adding' if f['worst'] > 0 else 'taking away'} {abs(f['worst']):.0f}% fuel {BAND_WHILE[f['band']]}")
        else:
            c["head"] = f"Starving on hard pulls{on}: the oxygen sensor reads lean almost the whole time"
        c["detail"] = ("The engine computer watches the oxygen sensor and corrects the fuel to keep the mix right. "
                       f"Up to {TRIM_OK:.0f}% is normal; past {TRIM_BAD:.0f}% it is covering for a fault.")
        other = judged.get("petrol" if v == "cng" else "cng") if v in ("petrol", "cng") else None
        tips = []
        if other and other["state"] == "good":
            if v == "cng":
                tips.append("Petrol is fine, so the engine itself is healthy and the fault is on the gas side: "
                            + ("the kit is giving too little gas. Have the installer re-tune it and check the gas filter and the reducer pressure."
                               if lean else "the kit is giving too much gas. Have the installer re-tune it."))
            else:
                tips.append("CNG is fine, so look at the petrol side: " + ("petrol injectors, filter or fuel pump." if lean else "a leaking petrol injector or too much fuel pressure."))
        elif other and other["state"] in ("watch", "bad") and ((other["worst"] or 0) > 0) == lean:
            tips.append("Both fuels are off the same way, so look at what they share: "
                        + ("an air leak after the throttle, or a tired oxygen sensor." if lean else "a clogged air filter, or a tired oxygen sensor."))
        else:
            tips.append("Usual causes: " + ("an air leak, too little fuel (on CNG: gas filter, reducer pressure, kit tuning) or a tired oxygen sensor."
                                            if lean else "too much fuel (on CNG: kit tuning), a clogged air filter or a tired oxygen sensor."))
        idle, cruise = trims["idle"][views.index(v)], trims["cruise"][views.index(v)]
        if idle is not None and cruise is not None and idle > TRIM_OK and cruise <= TRIM_OK:
            tips.append("Lean only at idle is the classic sign of an air leak, such as a split vacuum hose.")
        if f["starving"]:
            tips.append("Lean on hard pulls means the fuel supply can't keep up when the engine needs the most. On CNG that is a clogged gas filter, low reducer pressure, a nearly empty cylinder or the kit's full-load tuning.")
        c["next"] = " ".join(tips)
        return c

    # ---- oxygen sensor

    def _oxygen(self):
        c = {"id": "oxygen", "title": "Oxygen sensor", "cols": ["All driving"], "rows": []}
        sw = self._swing("all", ("idle", "cruise"), "front")
        wide = self._acc("all", ("idle", "cruise"), "LAMERR")
        own = [m for m in self.car.get("mode06") or [] if m.get("monitor") == "O2_B1S1" and m.get("tests")]
        own_ok = all(t.get("passed") for t in own[0]["tests"]) if own else None
        if sw.n == 0 and wide.n >= NEED["cruise"]:
            err = wide.mean
            c["state"] = "good" if abs(err) <= 3 else "watch" if abs(err) <= 8 else "bad"
            c["head"] = (f"Wideband sensor reads within {abs(err):.0f}% of the target mix" if c["state"] == "good"
                         else f"Wideband sensor reads {abs(err):.0f}% {'lean' if err > 0 else 'rich'} of the target mix")
            c["detail"] = "This car has a wideband sensor, which measures the exact mix. It should sit on the engine computer's target when cruising and idling."
            c["rows"].append({"k": "Measured mix against the target", "vals": [f"{abs(err):.1f}% {'lean' if err > 0 else 'rich'}"]})
        elif sw.n < 40:
            none = not (self.have & {"O2_B1S1", "O2_S1_LAMBDA"}) and sum(self._secs_all().values()) >= 90
            c["state"] = "na" if none else "wait"
            c["head"] = "This car doesn't share its oxygen sensor reading" if none else "Collecting"
            c["detail"] = ("No oxygen sensor voltage came back over standard OBD." if none
                           else "Needs a few minutes of warm idling and steady driving.")
        else:
            lo, hi, mean = sw.pct(0.05), sw.pct(0.95), sw.acc.mean
            mid = max(0.0, 1.0 - sw.lean - sw.rich)
            if hi - lo < 0.3:
                c["state"] = "bad"
                c["head"] = f"Barely moving: stuck around {mean:.2f} V"
                c["next"] = ("A healthy sensor swings between about 0.1 and 0.9 V. Stuck low means the mix really is lean, or the sensor is dead; "
                             "stuck high means rich or a contaminated sensor. Check the air-fuel mixture card first: if the fuel corrections are normal, suspect the sensor.")
            elif mid > 0.5:
                c["state"] = "watch"
                c["head"] = f"Slow: spends {mid:.0%} of the time between lean and rich"
                c["next"] = "A healthy sensor snaps from lean to rich and back. One that lingers in the middle is ageing or coated with soot, and the engine computer corrects the fuel late."
            elif sw.rich < 0.2 or sw.rich > 0.8:
                c["state"] = "watch"
                c["head"] = f"Reads {'lean' if sw.rich < 0.2 else 'rich'} {max(sw.lean, sw.rich):.0%} of the time"
                c["next"] = "It should split its time about evenly. This is more often the mixture than the sensor: see the air-fuel mixture card."
            else:
                c["state"] = "good"
                c["head"] = f"Switching properly between lean ({lo:.2f} V) and rich ({hi:.2f} V)"
            c["detail"] = "The front oxygen sensor tells the engine computer whether the mix is lean or rich. When warm it should keep flipping between the two."
            c["rows"].append({"k": "Swings between", "vals": [f"{lo:.2f} V and {hi:.2f} V"]})
            c["rows"].append({"k": "Time spent lean · in between · rich", "vals": [f"{sw.lean:.0%} · {mid:.0%} · {sw.rich:.0%}"],
                              "seg": [round(sw.lean, 3), round(mid, 3), round(sw.rich, 3)]})
            if sw.span >= 20 and sw.pairs / sw.span >= 1.5:
                c["rows"].append({"k": f"Flips per 10 seconds, sampled {sw.pairs / sw.span:.1f} times a second", "vals": [f"{sw.cross / sw.span * 10:.0f}"]})
        if own_ok is not None:
            c["rows"].append({"k": "Engine computer's own test of this sensor", "vals": ["Pass" if own_ok else "Fail"]})
            if not own_ok:
                c["state"], c["head"] = "bad", "Failed the engine computer's own sensor test"
        rear = self._swing("all", ("idle", "cruise"), "rear")
        if rear.n >= 40:
            lo, hi = rear.pct(0.05), rear.pct(0.95)
            busy = hi - lo >= 0.5
            c["rows"].append({"k": "Rear sensor, after the catalytic converter",
                              "vals": [f"swinging {lo:.2f} to {hi:.2f} V" if busy else f"steady around {rear.acc.mean:.2f} V"]})
            if busy:
                c["next"] = (c.get("next", "") + " The rear sensor should stay steady; one that swings like the front sensor means the catalytic converter is no longer storing oxygen well.").strip()
        return c

    # ---- throttle body and idle

    def _idle_check(self, views):
        c = {"id": "idle", "title": "Throttle body and idle", "cols": [MODE_LABEL[v] for v in views], "rows": []}
        cols, found = {"rpm": [], "sd": [], "thr": [], "map": []}, {}
        for v in views:
            sds = [x for m in self._modes(v) for x in self.idle_sd[m]]
            rpm = Acc()
            for m in self._modes(v):
                rpm.merge(self.idle_rpm[m])
            sd = statistics.median(sds) if len(sds) >= 2 else None
            rt, th, mp = (self._acc(v, ("idle",), k) for k in ("RTHR", "THR", "MAP"))
            rtv = rt.mean if rt.n >= NEED["idle"] else None
            states = []
            if sd is not None:
                states.append("good" if sd < IDLE_SD_OK else "watch" if sd < IDLE_SD_BAD else "bad")
                if rtv is not None:
                    states.append("good" if rtv <= IDLE_THR_OK else "watch" if rtv <= IDLE_THR_BAD else "bad")
            found[v] = {"state": worst(states), "sd": sd, "rthr": rtv}
            cols["rpm"].append(plain(rpm.mean if sd is not None else None, " rpm"))
            cols["sd"].append("—" if sd is None else f"±{sd:.0f} rpm")
            cols["thr"].append(f"{rtv:.1f}%" if rtv is not None else f"{th.mean:.1f}% raw" if th.n >= NEED["idle"] else "—")
            cols["map"].append(plain(mp.mean if mp.n >= NEED["idle"] else None, " kPa"))
        for k, name in (("rpm", "Idle speed"), ("sd", "How much the idle wanders"), ("thr", "Throttle opening needed to idle, above closed"), ("map", "Intake pressure at idle")):
            if any(x != "—" for x in cols[k]) or k in ("rpm", "sd"):
                c["rows"].append({"k": name, "vals": cols[k]})
        judged = {v: f for v, f in found.items() if f["state"]}
        c["state"] = worst(f["state"] for f in judged.values()) or "wait"
        c["detail"] = ("Carbon on the throttle body chokes the small gap the engine idles through. The engine computer answers by opening the throttle "
                       "further, and the idle starts to wander. A/C and headlights also load the idle, so check with them off.")
        if c["state"] == "wait":
            c["head"] = "Collecting"
            c["detail"] = "Needs about a minute of idling at a standstill with the engine warm."
            return c
        v = max(judged, key=lambda k: (RANK[judged[k]["state"]], judged[k]["sd"] or 0))
        f, on = judged[v], ("" if v in ("all", "unmarked") else " on " + MODE_LABEL[v])
        if c["state"] == "good":
            c["head"] = f"Idle is steady (±{f['sd']:.0f} rpm)" + (f" and the throttle opens only {f['rthr']:.0f}% to hold it" if f["rthr"] is not None else "")
            c["detail"] = "No sign of a dirty throttle body. " + c["detail"]
            return c
        parts = []
        if f["sd"] >= IDLE_SD_OK:
            parts.append(f"Idle is {'hunting' if f['sd'] >= IDLE_SD_BAD else 'uneven'}{on} (±{f['sd']:.0f} rpm)")
        if f["rthr"] is not None and f["rthr"] > IDLE_THR_OK:
            parts.append(f"{'the' if parts else 'The'} throttle has to open {f['rthr']:.0f}% just to idle{'' if parts else on}")
        c["head"] = " and ".join(parts)
        other = judged.get("petrol" if v == "cng" else "cng") if v in ("petrol", "cng") else None
        if other and other["state"] == "good" and v == "cng":
            c["next"] = "The idle is fine on petrol and only unsettled on CNG, which points at the gas side (the kit's idle tuning, gas injectors or reducer) and not at the throttle body."
        else:
            c["next"] = ("A dirty throttle body is the usual cause; an air leak or a misfire does the same. Have the throttle body cleaned and the idle re-learned, "
                         "then compare these numbers again.")
        return c

    # ---- misfires

    def _misfire(self):
        c = {"id": "misfire", "title": "Spark plug misfires", "cols": ["This trip", "Average of last 10 trips"], "rows": []}
        if self.imported:
            c["state"], c["badge"], c["head"] = "na", "Not recorded", "Not in an imported recording"
            c["detail"] = ("A phone app's log holds live readings only. Misfire counters and fault codes are read when this dashboard itself is "
                           "connected to the car. The idle steadiness in the throttle body card is the next best sign.")
            return c
        cyls, codes = self._misfire_cyls(), self._codes(r"P030\d")
        for x in cyls:
            c["rows"].append({"k": f"Cylinder {x['n']}", "vals": [plain(x["now"]), plain(x["avg"], nd=1)]})
        marked = self.bifuel and any(sum(self.secs[m].values()) > 0 for m in ("petrol", "cng"))
        by_fuel = f" Counted since the fuel was marked: {self.mis['petrol']:.0f} on petrol, {self.mis['cng']:.0f} on CNG." if cyls and marked else ""
        c["detail"] = ("The engine computer feels every failed burn as a stumble of the crankshaft and counts it against the cylinder that caused it. "
                       "A few now and then are normal." + by_fuel)
        if not cyls and not (self.car.get("dtcs") or {}).get("updated"):
            c["state"], c["head"], c["detail"] = "wait", "Collecting", "Waiting for the engine computer's fault memory and misfire counters."
            return c
        total = sum(x["now"] or 0 for x in cyls)
        avg = max([x["avg"] or 0 for x in cyls] or [0])
        hot = max(cyls, key=lambda x: (x["now"] or 0) + (x["avg"] or 0)) if cyls else None
        if codes:
            c["state"], c["head"] = "bad", "Misfire fault code stored: " + ", ".join(codes)
        elif any(not x["pass"] for x in cyls):
            c["state"], c["head"] = "bad", "Misfires are over the engine computer's limit on cylinder " + ", ".join(str(x["n"]) for x in cyls if not x["pass"])
        elif not cyls:
            c["state"], c["badge"] = "info", "No fault codes"
            c["head"] = "No misfire fault codes"
            c["detail"] = ("This engine computer doesn't share its per-cylinder misfire counters, so only misfires bad enough to set a fault code show here. "
                           "The idle steadiness in the throttle body card is the next best sign.")
            return c
        elif total >= 10 or avg >= 5:
            c["state"] = "watch"
            c["head"] = f"{total:.0f} misfires this trip, most on cylinder {hot['n']}"
        else:
            c["state"] = "good"
            c["head"] = "No misfires counted on any cylinder" if total == 0 and avg == 0 else f"Only {total:.0f} misfire{'' if total == 1 else 's'} this trip: within normal"
        if c["state"] != "good":
            c["next"] = ("One cylinder standing out points at that cylinder's spark plug, coil or injector. Misfires that come on CNG but not on petrol mean weak spark: "
                         "gas is harder to light, so worn plugs, too wide a plug gap or a tired coil show up on CNG first.")
        return c

    # ---- spark strength

    def _spark(self):
        c = {"id": "spark", "title": "Spark strength (plug voltage)", "cols": ["Reading"], "rows": []}
        volt = self._acc("all", BANDS, "VOLT")
        coil = self._codes(r"P035\d")
        cyls = self._misfire_cyls()
        c["rows"].append({"k": "Voltage at the spark plug", "vals": ["Not available through the OBD port"]})
        c["rows"].append({"k": "Supply to the ignition coils, engine running",
                          "vals": [f"{volt.mean:.1f} V average, lowest {volt.lo:.1f} V" if volt.n >= 5 else "—"]})
        if self.bifuel:
            c["rows"].append({"k": "Misfires counted while on CNG", "vals": ["Not in an imported recording" if self.imported else plain(self.mis["cng"]) if cyls else "Not reported by this car"]})
        c["rows"].append({"k": "Ignition coil fault codes", "vals": ["Not in an imported recording" if self.imported else ", ".join(coil) or ("None" if (self.car.get("dtcs") or {}).get("updated") else "—")]})
        c["detail"] = ("The engine computer never measures the thousands of volts at the plug, so no OBD reader can show it; a workshop uses a spark tester or an "
                       "ignition scope. What can be seen here is what feeds the spark and what a weak spark causes.")
        if coil:
            c["state"], c["head"] = "bad", "Ignition coil fault code stored: " + ", ".join(coil)
            c["next"] = "The last digit is the cylinder. Check that coil, its connector and its plug."
        elif volt.n >= 5 and volt.mean < VOLT_LOW:
            c["state"], c["head"] = "watch", f"Charging voltage is low ({volt.mean:.1f} V), so the coils make a weaker spark"
            c["next"] = "A healthy alternator holds 13.5 to 14.6 V with the engine running. Have the battery, alternator and belt checked."
        elif cyls and self.mis["cng"] >= 5 and self.mis["cng"] > 2 * self.mis["petrol"]:
            c["state"], c["head"] = "watch", f"Misfires come on CNG ({self.mis['cng']:.0f}) and not on petrol ({self.mis['petrol']:.0f}): the spark is too weak for gas"
            c["echo"] = True                              # the misfire card already counts this one
            c["next"] = "Gas needs a stronger spark than petrol. Fit fresh plugs with the gap the kit maker recommends (usually a little tighter), and check the coils."
        elif volt.n < 5:
            c["state"], c["head"] = "wait", "Collecting"
        else:
            c["state"], c["badge"] = "info", "No warning signs"
            c["head"] = f"Can't be measured directly. The coils get a healthy {volt.mean:.1f} V" + ("" if self.imported else " and nothing points at weak spark")
        return c

    # ---- spark timing and the CKP advancer

    def _timing(self):
        t = {"rows": [], "state": None, "head": None, "detail": None}
        judged = []
        for b in BANDS:
            a = self._acc("all", (b,), "TIMING")
            row = {"band": b, "label": BAND_LABEL[b], "all": round(a.mean, 1) if a.n >= NEED[b] else None, "petrol": None, "cng": None, "diff": None}
            if self.bifuel:
                p, c, d = self._matched(b, "TIMING")
                row.update(petrol=None if p is None else round(p, 1), cng=None if c is None else round(c, 1), diff=None if d is None else round(d, 1))
                if d is not None and b != "idle":         # idle timing is moved around by idle control: not a fair comparison
                    judged.append((d, b))
            t["rows"].append(row)
        if not self.bifuel:
            return t
        if not judged:
            t["state"], t["head"] = "wait", "Not compared yet"
            t["detail"] = ("Mark the fuel, then drive the same way on both: a few minutes of cruising and a couple of hard pulls on petrol, and the same on CNG. "
                           "Only driving at the same engine speed and load on both fuels is compared.")
            return t
        lo, hi = min(judged), max(judged)
        if lo[0] <= -TIMING_DIFF:
            t["state"] = "watch"
            t["head"] = f"On CNG the engine computer takes {abs(lo[0]):.0f}° of timing away {BAND_WHILE[lo[1]]}"
            t["detail"] = ("In the same driving it asks for less spark timing on CNG than on petrol. The usual reason for pulling timing back is knock, "
                           "and on CNG knock means too much advance is being added. Have the installer step the advancer down one setting and compare again.")
        elif hi[0] >= TIMING_DIFF:
            t["state"] = "good"
            t["head"] = f"On CNG the engine computer asks for {hi[0]:.0f}° more timing {BAND_WHILE[hi[1]]}"
            t["detail"] = ("Most likely petrol was being held back by knock control and CNG is not. This is the engine computer's own doing; "
                           "whatever the advancer adds comes on top and does not show in these numbers.")
        elif not any(b == "pull" for _, b in judged):     # knock shows under load first: cruising alone can't clear it
            t["state"] = "wait"
            t["head"] = "Same timing on both fuels while cruising. Hard pulls are not compared yet"
            t["detail"] = (f"Within {TIMING_DIFF:.0f}° while cruising. Knock from too much advance shows on hard pulls first, and there are not enough of those "
                           "at the same engine speed on both fuels yet. Four or five full-throttle pulls in the same gear on petrol, and the same on CNG, are enough.")
        else:
            t["state"] = "good"
            t["head"] = "The engine computer asks for the same timing on both fuels"
            t["detail"] = (f"Within {TIMING_DIFF:.0f}° in the same driving, and it is not pulling timing back on CNG, so there is no sign of knock from too much advance. "
                           "What this cannot tell you is whether the advancer is working: it adds its degrees after the engine computer, so a working advancer and a dead one look the same here.")
        return t

    def _secs_all(self):
        return {b: sum(self.secs[m][b] for m in MODES) for b in BANDS}

    # ---- a finished recording

    def _lacking(self, check):
        """The readings a recording would have needed for this check and did not hold, as the phone app names them."""
        names, label = RECORD[check]
        out = [label] if names and not self.got.intersection(names) else []
        if not self.got.intersection(LOAD_READINGS):
            out.append("Calculated engine load")
        return out

    def _not_logged(self, lack):
        """Why readings are missing from a recording and what to do about it, which depends on how the app chooses what it logs."""
        it = "it" if len(lack) == 1 else "them"
        if self.app == "OBD2 Logger":                     # it logs every sensor on its own list that the car offers: there is no page to add one to
            return (f"which {'is' if len(lack) == 1 else 'are'} not in the recording. OBD2 Logger logs every sensor it can read from this car by itself, "
                    f"so there is nothing to switch on in that app. Car Scanner may be able to record {it}.")
        return f"which the phone app did not log. Put {it} on the app's page and record again."

    def _close_recording(self, checks, timing):
        """Nothing more will come in from a recording, so a check still waiting says why it stayed empty.
        Returns every reading the recording lacked."""
        lacked = []
        for c, cid in [(c, c["id"]) for c in checks] + [(timing, "timing")]:
            if c.get("state") not in ("wait", "na") or cid not in RECORD:
                continue
            lack = self._lacking(cid)
            lacked += [x for x in lack if x not in lacked]
            if lack:
                c["state"], c["badge"], c["head"] = "na", "Not recorded", "Not in this recording"
                c["detail"] = f"This check needs {' and '.join(lack)}, {self._not_logged(lack)}"
                c["rows"] = [] if cid == "timing" else [r for r in c["rows"] if any(v != "—" for v in r["vals"])]
            elif c["state"] == "na":
                continue
            elif cid == "timing":
                c["badge"] = "Not compared"
                if not any(r["diff"] is not None for r in c["rows"]):
                    c["detail"] = ("This compares the same driving on both fuels. Record one file on petrol and one on CNG in the same outing, "
                                   "with a few minutes of cruising and a couple of hard pulls on each, and import both together.")
            else:
                c["badge"], c["head"] = "Too little driving", "Not enough of the right driving in this recording"
        return sorted(lacked, key=lambda x: x != "Calculated engine load")      # the one every check needs comes first

    def report(self, now=None):
        now = now or time.time()
        if self._rep is not None and now - self._rep_t < 1.0:
            return self._rep
        views = self._views()
        checks = [self._mixture(views), self._oxygen(), self._idle_check(views), self._misfire(), self._spark()]
        timing = self._timing()
        lacked = self._close_recording(checks, timing) if self.imported else []
        flagged =[c for c in checks + [timing] if c["state"] in ("watch", "bad") and not c.get("echo")]
        judged = [c for c in checks if c["state"] in RANK]
        cold = self.coolant is not None and self.coolant < WARM_C
        if flagged:
            verdict = {"state": worst(c["state"] for c in flagged), "title": f"{len(flagged)} thing{'' if len(flagged) == 1 else 's'} to look at",
                       "text": " ".join(c["head"] + "." for c in flagged)}
        elif len(judged) >= 3 and self._secs_all()["cruise"] < 60:
            verdict = {"state": "wait", "title": "Fine so far", "text": "Nothing wrong at idle. A few minutes of driving will complete the check."}
        elif len(judged) >= 3:
            fuels = [MODE_LABEL[v] for v in views if v in ("petrol", "cng")]
            verdict = {"state": "good", "title": "Burning cleanly",
                       "text": ("Mixture, oxygen sensor and idle all look right" if self.imported else "Mixture, oxygen sensor, idle and misfires all look right")
                               + (f" on {' and '.join(fuels).lower().replace('cng', 'CNG')}" if fuels else "") + "."
                               + (" Misfires and fault codes are not in an imported recording." if self.imported else "")}
        elif self.imported:
            verdict = {"state": "wait", "title": "Not enough in this recording",
                       "text": (f"The check-up needs {', '.join(lacked)}, {self._not_logged(lacked)} "
                                "The trip figures above don't depend on them." if lacked
                                else "The checks need the engine warm, about a minute of idling at a standstill and a few minutes of steady driving.")}
        else:
            verdict = {"state": "wait", "title": "Warming up" if cold and self.running else "Collecting",
                       "text": (f"The engine is at {self.coolant:.0f} °C. The checks start at {WARM_C:.0f} °C, once the engine computer is fine-tuning the fuel." if cold and self.running
                                else "Engine warm, about a minute of idling and a few minutes of driving are enough for a first result.")}
        self._rep_t = now
        self._rep = {"bifuel": self.bifuel, "fuel_mode": self.mode, "fuel_since": self.mode_t, "advancer_deg": self.advancer,
                     "running": self.running, "coolant": self.coolant, "settling": now < self.settle_until,
                     "seconds": {m: {b: round(self.secs[m][b]) for b in BANDS} for m in MODES}, "cold_s": round(self.cold_s),
                     "views": views, "verdict": verdict, "checks": checks, "timing": timing}
        return self._rep
