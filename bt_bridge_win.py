"""
ELM327 Bluetooth -> TCP bridge for Windows (the counterpart of bt_bridge.py, which is macOS only).

What it does
  * Finds the paired ELM327 by name or address and opens its Bluetooth serial link:
    the "Standard Serial over Bluetooth link" COM port Windows creates when you pair it,
    or, if there is no COM port, a direct RFCOMM socket to the adapter.
  * Keeps that link open for as long as the bridge runs.
  * If the link closes, or the adapter stops answering, it closes and re-opens it.
  * Serves the raw byte stream on 127.0.0.1:35000, so any OBD software can use
    it (python-obd: obd.OBD("socket://127.0.0.1:35000")). Clients may connect
    and disconnect as often as they like; the Bluetooth link is unaffected.
  * Writes logs/bridge_status.json in the same format as the macOS bridge, so the
    dashboard does not care which one is running.

Settings (environment variables)
  OBD_BT_NAME     Bluetooth name of the adapter (default OBDII; names starting with OBD, ELM, V-LINK also match)
  OBD_BT_ADDR     Bluetooth address, e.g. 01-23-45-67-89-BA (overrides the name)
  OBD_COM_PORT    skip the search and use this port, e.g. COM5 (any pyserial URL works,
                  so a WiFi ELM327 is socket://192.168.0.10:35000)
  OBD_BT_CHANNEL  RFCOMM channel for the direct-socket fallback (default 1)
  OBD_TCP_PORT    local TCP port to serve on (default 35000)

    .venv\\Scripts\\python.exe bt_bridge_win.py --list     show Bluetooth serial ports and paired devices
"""
import json, os, queue, re, signal, socket, sys, threading, time, traceback

import serial
from serial.tools import list_ports

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = {
    "address": os.environ.get("OBD_BT_ADDR", ""),      # e.g. 01-23-45-67-89-BA; blank = find by name
    "name": os.environ.get("OBD_BT_NAME", "OBDII"),
    "port": os.environ.get("OBD_COM_PORT", ""),        # e.g. COM5; blank = find the adapter's port
    "channel": int(os.environ.get("OBD_BT_CHANNEL", "1")),
    "baud": int(os.environ.get("OBD_BAUD", "38400")),
    "tcp_port": int(os.environ.get("OBD_TCP_PORT", "35000")),
}
LOGS = os.path.join(HERE, "logs")
STATUS_FILE = os.path.join(LOGS, "bridge_status.json")
LOG_FILE = os.path.join(LOGS, "bridge.log")
STALL_SECONDS = 6.0      # sent bytes, nothing back for this long -> link is stuck
NAME_PREFIXES = ("OBD", "ELM", "V-LINK", "VLINK")
os.makedirs(LOGS, exist_ok=True)


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    try:                                    # started without a console (pythonw): the file is the only log
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout is not None:
        try:
            print(line, flush=True)
        except (OSError, UnicodeError):
            pass


def norm_addr(a):
    """Any spelling of a Bluetooth address -> 12 upper-case hex digits."""
    return re.sub(r"[^0-9A-F]", "", (a or "").upper())


def fmt_addr(a):
    return "-".join(a[i:i + 2] for i in range(0, 12, 2))


# ---------- discovery ----------
def paired_devices():
    """{address: name} of every Bluetooth device paired with this PC."""
    out = {}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices") as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                addr = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, addr) as k:
                        raw, _ = winreg.QueryValueEx(k, "Name")
                    name = raw.split(b"\0")[0].decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                except OSError:
                    name = ""
                out[norm_addr(addr)] = name
    except (ImportError, OSError):
        pass
    return out


def bt_ports():
    """{address: COM port} for outgoing Bluetooth serial ports. Incoming ports have no address and are skipped."""
    out = {}
    for p in list_ports.comports():
        hwid = (p.hwid or "").upper()
        if "BTHENUM" not in hwid:
            continue
        m = re.search(r"&([0-9A-F]{12})_", hwid)
        if m and m.group(1) != "0" * 12:
            out[m.group(1)] = p.device
    return out


def find_adapter():
    """-> (name, address, COM port or None). Address first, then exact name, then a name that looks like an ELM327."""
    names, ports = paired_devices(), bt_ports()
    want = norm_addr(CONF["address"])
    if want:
        if want in names or want in ports:
            return names.get(want) or CONF["name"], want, ports.get(want)
        raise RuntimeError(f"No paired Bluetooth device with address {CONF['address']}. Pair the adapter in Settings > Bluetooth & devices first.")
    for test in (lambda n: n == CONF["name"], lambda n: n.upper().startswith(NAME_PREFIXES)):
        for addr, name in names.items():
            if name and test(name):
                return name, addr, ports.get(addr)
    seen = ", ".join(f"{n!r}" for n in names.values() if n) or "none"
    raise RuntimeError(f"No paired Bluetooth device named {CONF['name']!r} (paired devices: {seen}). "
                       "Pair the adapter in Settings > Bluetooth & devices, or set OBD_BT_NAME / OBD_COM_PORT.")


# ---------- links: both give read() -> bytes (b'' on timeout), write(), close(), and raise OSError when the link dies ----------
class SerialLink:
    error = None        # set by the reader thread when the link dies; the main loop acts on it

    def __init__(self, port):
        self.label = port
        # opening an outgoing Bluetooth COM port makes Windows connect to the adapter; it blocks until that is done
        self.ser = serial.serial_for_url(port, baudrate=CONF["baud"], timeout=0.05, write_timeout=3)

    def read(self):
        try:
            # whatever has arrived, or wait (up to the timeout) for one byte: never sit on a finished reply
            return self.ser.read(self.ser.in_waiting or 1)
        except (serial.SerialException, TypeError, AttributeError) as e:    # the last two: port closed under us
            raise OSError(str(e))

    def write(self, data):
        try:
            self.ser.write(data)
        except (serial.SerialException, TypeError, AttributeError) as e:    # includes write timeouts
            raise OSError(str(e))

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


class RfcommLink:
    """Direct Bluetooth socket to the adapter, for when Windows did not create a COM port for it."""
    error = None

    def __init__(self, addr, channel):
        self.label = f"rfcomm ch {channel}"
        self.sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        try:
            self.sock.settimeout(15)
            self.sock.connect((":".join(addr[i:i + 2] for i in range(0, 12, 2)), channel))
            self.sock.settimeout(0.05)
        except OSError:
            self.sock.close()
            raise

    def read(self):
        try:
            data = self.sock.recv(4096)
        except socket.timeout:
            return b""
        if not data:
            raise OSError("adapter closed the connection")
        return data

    def write(self, data):
        self.sock.settimeout(3)
        try:
            self.sock.sendall(data)
        finally:
            self.sock.settimeout(0.05)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Bridge:
    def __init__(self):
        self.link = None
        self.target = None             # (name, address, port) of the adapter once found
        self.tx = queue.Queue()
        self.client = None
        self.client_lock = threading.Lock()
        self.probe_buf = None          # when not None, rx goes here (link self-test)
        self.last_tx = 0.0
        self.last_rx = 0.0
        self.pending = False           # bytes sent, waiting for any reply
        self.backoff = 1.0
        self.fails = 0
        self.settle = False            # Windows needs a moment after a port is closed before it can be re-opened
        self.st_lock = threading.Lock()
        self.st = {
            "state": "starting", "device": None, "address": None, "rfcomm_channel": None, "port": None,
            "link_generation": 0, "reconnects": 0, "stalls": 0, "client": None,
            "bytes_tx": 0, "bytes_rx": 0, "last_error": None, "since": None,
            "pid": os.getpid(), "tcp_port": CONF["tcp_port"], "updated": time.time(),
        }
        self.write_status()

    # ---------- status ----------
    def write_status(self, **kw):
        with self.st_lock:
            self.st.update(kw)
            self.st["updated"] = time.time()
            tmp = STATUS_FILE + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.st, f)
            except OSError:
                return
            for _ in range(5):          # the dashboard may have the file open for reading at this very moment
                try:
                    os.replace(tmp, STATUS_FILE)
                    return
                except OSError:
                    time.sleep(0.02)

    # ---------- bluetooth ----------
    def open_link(self):
        self.write_status(state="connecting")
        if self.settle:
            time.sleep(2.0)
            self.settle = False
        if CONF["port"]:
            name, addr, port = CONF["name"], norm_addr(CONF["address"]) or None, CONF["port"]
        else:
            if self.target is None:
                self.target = find_adapter()
            name, addr, port = self.target
        self.write_status(device=name, address=fmt_addr(addr) if addr else None, port=port,
                          rfcomm_channel=None if port else CONF["channel"])

        if port:
            try:
                link = SerialLink(port)
            except serial.SerialException as e:
                raise RuntimeError(f"Could not open {port} ({e}). Is the adapter powered and in range?")
        else:
            try:
                link = RfcommLink(addr, CONF["channel"])
            except OSError as e:
                raise RuntimeError(f"Bluetooth connection to {name} failed ({e}). Is the adapter powered and in range?")
        self.link = link
        threading.Thread(target=self.link_reader, args=(link,), daemon=True).start()

        # Self-test: make sure bytes really flow both ways before any client is told the link is up.
        reply = self.probe(b"ATI\r", 4.0)
        if b">" not in reply:
            self.close_link()
            raise RuntimeError(f"{link.label} opened but the adapter is silent; will reset the link")
        ident = reply.replace(b"\r", b" ").replace(b">", b"").strip().decode(errors="replace")
        self.backoff = 1.0
        self.fails = 0
        gen = self.st["link_generation"] + 1
        log(f"link up: {name} {fmt_addr(addr) if addr else ''} on {link.label} -> {ident!r} (generation {gen})")
        self.write_status(state="up", link_generation=gen, since=time.time(), last_error=None, adapter=ident)

    def link_reader(self, link):
        """One thread per link: everything the adapter sends goes to the client (or to the self-test).
        A dead link is only flagged here; the main loop is the one place that changes link state."""
        try:
            while self.link is link:
                chunk = link.read()
                if chunk:
                    self.on_rx(chunk)
        except Exception as e:
            link.error = e

    def probe(self, data, timeout):
        self.probe_buf = bytearray()
        self.write_raw(data)
        end = time.time() + timeout
        while time.time() < end and b">" not in self.probe_buf and self.link.error is None:
            time.sleep(0.02)
        out, self.probe_buf = bytes(self.probe_buf or b""), None
        self.pending = False
        return out

    def write_raw(self, data):
        link = self.link
        if link is None:
            raise RuntimeError("link is down")
        try:
            link.write(data)
        except OSError as e:
            raise RuntimeError(f"Bluetooth write failed ({e})")
        now = time.time()
        if not self.pending:
            self.pending = True
            self.last_tx = now
        self.st["bytes_tx"] += len(data)

    def drop_client(self):
        """Tell the TCP client the link is gone so it fails fast instead of waiting on a dead adapter."""
        with self.client_lock:
            c, self.client = self.client, None
        if c is not None:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass
            self.st["client"] = None

    def close_link(self):
        self.drop_client()
        link, self.link = self.link, None
        if link is not None:
            link.close()
            self.settle = True
        while not self.tx.empty():          # queued client bytes were meant for the link that just died
            self.tx.get_nowait()

    def on_rx(self, chunk):
        self.last_rx = time.time()
        self.pending = False
        self.st["bytes_rx"] += len(chunk)
        buf = self.probe_buf
        if buf is not None:
            buf += chunk
            return
        with self.client_lock:
            c = self.client
        if c is not None:
            try:
                c.sendall(chunk)
            except OSError:
                pass

    # ---------- tcp ----------
    def tcp_server(self, srv):
        log(f"serving ELM327 on tcp://127.0.0.1:{CONF['tcp_port']}")
        while True:
            conn, addr = srv.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self.st["state"] != "up":        # nothing to talk to: fail fast, like a dropped link
                conn.close()
                continue
            with self.client_lock:
                old, self.client = self.client, conn
            if old is not None:
                try:
                    old.close()
                except OSError:
                    pass
            self.st["client"] = f"{addr[0]}:{addr[1]}"
            log(f"client connected {addr}")
            threading.Thread(target=self.client_reader, args=(conn,), daemon=True).start()

    def client_reader(self, conn):
        try:
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                self.tx.put(data)
        except OSError:
            pass
        with self.client_lock:
            if self.client is conn:
                self.client = None
                self.st["client"] = None
        log("client disconnected")

    # ---------- main loop ----------
    def run(self, srv):
        threading.Thread(target=self.tcp_server, args=(srv,), daemon=True).start()
        last_status = 0
        while True:
            if self.link is None:
                try:
                    if self.st["state"] == "up":
                        self.write_status(state="down")
                    self.open_link()
                    if self.st["link_generation"] > 1:
                        self.write_status(reconnects=self.st["reconnects"] + 1)
                except Exception as e:
                    if str(e) != self.st["last_error"]:      # an unplugged adapter fails the same way for hours: log it once
                        log(f"connect failed: {e}")
                    # every 3rd failure look the adapter up again (its COM port changes if it is re-paired)
                    self.fails += 1
                    if self.fails % 3 == 0:
                        self.target = None
                    self.write_status(state="down", last_error=str(e))
                    # drop queued client bytes; they were meant for a dead link
                    while not self.tx.empty():
                        self.tx.get_nowait()
                    time.sleep(self.backoff)
                    self.backoff = min(self.backoff * 2, 15.0)
                    continue

            if self.link.error is not None:
                log(f"Bluetooth link closed by adapter/OS ({self.link.error})")
                self.close_link()
                self.write_status(state="down", last_error="channel closed")
                continue

            try:
                data = self.tx.get(timeout=0.05)
            except queue.Empty:
                data = None
            try:
                while data is not None:
                    self.write_raw(data)
                    data = None if self.tx.empty() else self.tx.get_nowait()
            except Exception as e:
                log(f"write error: {e}")
                self.close_link()
                continue

            if self.pending and time.time() - self.last_tx > STALL_SECONDS:
                log("adapter stopped answering; recycling Bluetooth link")
                self.write_status(stalls=self.st["stalls"] + 1, last_error="adapter stopped answering")
                self.pending = False
                self.close_link()
                continue

            if time.time() - last_status > 1:
                self.write_status()
                last_status = time.time()

    def shutdown(self, *_):
        log("shutting down")
        self.write_status(state="stopped")
        self.close_link()
        os._exit(0)


def listen():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # No SO_REUSEADDR here: on Windows it would let a second bridge share the port. This bind is the single-instance lock.
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    srv.bind(("127.0.0.1", CONF["tcp_port"]))
    srv.listen(4)
    return srv


def list_devices():
    names, ports = paired_devices(), bt_ports()
    print("Paired Bluetooth devices:")
    for addr in sorted(set(names) | set(ports)):
        looks = "   <- looks like an ELM327" if (names.get(addr) or "").upper().startswith(NAME_PREFIXES) else ""
        print(f"  {fmt_addr(addr)}  {names.get(addr) or '(unknown)':<28} {ports.get(addr) or 'no COM port':<12}{looks}")
    if not names and not ports:
        print("  none")
    try:
        name, addr, port = find_adapter()
        print(f"\nThe bridge would use: {name} ({fmt_addr(addr)}) on {port or 'a direct RFCOMM socket, channel ' + str(CONF['channel'])}")
    except RuntimeError as e:
        print(f"\n{e}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if "--list" in sys.argv[1:]:
        list_devices()
        sys.exit(0)
    try:
        srv = listen()
    except OSError:
        log(f"port {CONF['tcp_port']} is already in use: the bridge is already running")
        sys.exit(0)
    b = Bridge()
    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), b.shutdown)
    try:
        b.run(srv)
    except Exception:
        log(traceback.format_exc())
        b.write_status(state="crashed", last_error=traceback.format_exc(limit=2))
        raise
