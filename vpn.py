#!/usr/bin/env python3
"""
VPN Gate Japan Connector
Fetches free Japan VPN servers from VPN Gate (University of Tsukuba)
and connects via OpenVPN.
"""

import csv
import base64
import subprocess
import sys
import os
import time
import io
import json
import threading
import socket
import platform
from pathlib import Path

PLATFORM = platform.system()  # 'Windows', 'Darwin', 'Linux'

try:
    import urllib.request as urllib_request
except ImportError:
    print("Python 3 required.")
    sys.exit(1)

VPNGATE_API = "https://www.vpngate.net/api/iphone/"
OPENVPN_PATHS = {
    "Windows": [
        r"C:\Program Files\OpenVPN\bin\openvpn.exe",
        r"C:\Program Files (x86)\OpenVPN\bin\openvpn.exe",
    ],
    "Darwin": [
        "/usr/local/sbin/openvpn",       # Homebrew (Intel)
        "/opt/homebrew/sbin/openvpn",    # Homebrew (Apple Silicon)
        "/usr/sbin/openvpn",
    ],
    "Linux": [
        "/usr/sbin/openvpn",
        "/usr/bin/openvpn",
    ],
}
CONFIG_DIR = Path(__file__).parent / "configs"
CONFIG_DIR.mkdir(exist_ok=True)
CACHE_FILE = Path(__file__).parent / "server_cache.json"
CACHE_EXPIRY_DAYS = 7

current_process = None


# --- Cache functions ---

def load_cache():
    if not CACHE_FILE.exists():
        return {}
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        # Remove expired entries
        cutoff = time.time() - (CACHE_EXPIRY_DAYS * 86400)
        return {ip: v for ip, v in data.items() if v.get("last_success", 0) > cutoff}
    except Exception:
        return {}


def save_cache(cache):
    try:
        CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception:
        pass


def record_success(ip, connected_at):
    cache = load_cache()
    entry = cache.get(ip, {"successes": 0, "failures": 0})
    entry["successes"] = entry.get("successes", 0) + 1
    entry["last_success"] = connected_at
    entry["connected_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(connected_at))
    cache[ip] = entry
    save_cache(cache)


def record_failure(ip):
    cache = load_cache()
    entry = cache.get(ip, {"successes": 0, "failures": 0})
    entry["failures"] = entry.get("failures", 0) + 1
    cache[ip] = entry
    save_cache(cache)


def sort_by_cache(servers):
    """Put previously successful servers first, ordered by success count."""
    cache = load_cache()
    def score(s):
        entry = cache.get(s["ip"], {})
        successes = entry.get("successes", 0)
        failures = entry.get("failures", 0)
        # Higher score = try first. Penalise failures.
        return successes * 2 - failures
    return sorted(servers, key=score, reverse=True)


def is_admin():
    if PLATFORM == "Windows":
        try:
            import ctypes
            return ctypes.windll.shell32.IsUserAnAdmin()
        except Exception:
            return False
    else:
        return os.geteuid() == 0


def find_openvpn():
    for path in OPENVPN_PATHS.get(PLATFORM, []):
        if os.path.exists(path):
            return path
    return None


def fetch_japan_servers():
    print("Fetching Japan servers from VPN Gate...")
    try:
        req = urllib_request.Request(
            VPNGATE_API,
            headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib_request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"Failed to fetch server list: {e}")
        sys.exit(1)

    # VPN Gate CSV has a comment header line starting with '*'
    lines = [l for l in raw.splitlines() if not l.startswith("*") and l.strip()]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))

    servers = []
    for row in reader:
        if row.get("CountryShort", "").strip().upper() == "JP":
            try:
                speed = int(row.get("Speed", 0))
                score = int(row.get("Score", 0))
                config_b64 = row.get("OpenVPN_ConfigData_Base64", "").strip()
                if config_b64:
                    servers.append({
                        "host": row.get("HostName", "").strip(),
                        "ip": row.get("IP", "").strip(),
                        "speed": speed,
                        "score": score,
                        "ping": row.get("Ping", "?").strip(),
                        "operator": row.get("Operator", "").strip(),
                        "config_b64": config_b64,
                    })
            except (ValueError, KeyError):
                continue

    servers.sort(key=lambda x: x["speed"], reverse=True)
    return servers



def tcp_ping(ip, ports=(443, 1194, 1195), timeout=2):
    """Returns latency in ms if any port is reachable, else None."""
    for port in ports:
        try:
            start = time.time()
            sock = socket.create_connection((ip, port), timeout=timeout)
            sock.close()
            return round((time.time() - start) * 1000)
        except Exception:
            continue
    return None


def probe_servers(servers, max_workers=20):
    """TCP-ping all servers in parallel, return reachable ones sorted by latency."""
    results = {}
    lock = threading.Lock()

    def probe(server):
        ms = tcp_ping(server["ip"])
        if ms is not None:
            with lock:
                results[server["ip"]] = ms

    threads = [threading.Thread(target=probe, args=(s,), daemon=True) for s in servers]
    for t in threads[:max_workers]:
        t.start()
    for t in threads[:max_workers]:
        t.join(timeout=4)

    reachable = [s for s in servers if s["ip"] in results]
    reachable.sort(key=lambda s: results[s["ip"]])
    return reachable, results


def save_config(server):
    config_data = base64.b64decode(server["config_b64"]).decode("utf-8", errors="ignore")

    # Force TCP port 443 and fix cipher negotiation for OpenVPN 2.7+
    new_lines = []
    has_data_ciphers = False
    for line in config_data.splitlines():
        stripped = line.strip().lower()
        if stripped.startswith("proto "):
            new_lines.append("proto tcp")
        elif stripped.startswith("remote "):
            parts = line.strip().split()
            ip = parts[1] if len(parts) > 1 else server["ip"]
            new_lines.append(f"remote {ip} 443")
        elif stripped.startswith("data-ciphers"):
            has_data_ciphers = True
            new_lines.append(line)
        elif stripped.startswith("cipher "):
            # keep original cipher line but also add data-ciphers
            new_lines.append(line)
        else:
            new_lines.append(line)

    if not has_data_ciphers:
        new_lines.append("data-ciphers AES-128-CBC:AES-256-CBC:AES-128-GCM:AES-256-GCM")
        new_lines.append("data-ciphers-fallback AES-128-CBC")

    config_path = CONFIG_DIR / f"jp_{server['ip'].replace('.', '_')}.ovpn"
    config_path.write_text("\n".join(new_lines), encoding="utf-8")
    return str(config_path)


def get_current_ip():
    """Return current public IP and country."""
    try:
        req = urllib_request.Request(
            "https://ipinfo.io/json",
            headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib_request.urlopen(req, timeout=8) as resp:
            import json
            data = json.loads(resp.read().decode())
            ip = data.get("ip", "?")
            country = data.get("country", "?")
            city = data.get("city", "?")
            return ip, country, city
    except Exception:
        return None, None, None


def try_connect_server(openvpn, server, timeout=40):
    """Try connecting to a single server. Returns True if connected, False if failed."""
    config_path = save_config(server)
    cmd = [openvpn, "--config", config_path, "--auth-nocache", "--disable-dco"]

    print(f"  Trying {server['ip']} ({server['speed']//1_000_000}Mbps)...", flush=True)

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    lines = []
    connected = threading.Event()
    failed = threading.Event()

    def reader():
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            lines.append(line)
            if "Initialization Sequence Completed" in line:
                connected.set()
                return
            if any(err in line for err in ["AUTH_FAILED", "Connection refused"]):
                failed.set()
                return

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    deadline = time.time() + timeout
    while time.time() < deadline:
        if connected.is_set():
            break
        if failed.is_set():
            break
        time.sleep(0.5)

    if not connected.is_set():
        reason = lines[-1] if lines else "timed out"
        print(f"  Failed ({reason[:80]})")
        record_failure(server["ip"])
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        return False, None

    # Record success and show current IP
    connected_at = time.time()
    record_success(server["ip"], connected_at)
    cache = load_cache()
    total = cache.get(server["ip"], {}).get("successes", 1)

    print(f"\n[CONNECTED] Japan VPN active! (server: {server['ip']}, connected {total}x total)")
    print("Checking your IP...", flush=True)
    ip, country, city = get_current_ip()
    if ip:
        print(f"Your IP : {ip}")
        print(f"Location: {city}, {country}")
    print("\nPress Ctrl+C to disconnect.\n")

    try:
        t.join()
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        proc.wait()
        raise
    return True, proc


def connect(server_index=0):
    if not is_admin():
        print("ERROR: OpenVPN requires administrator privileges.")
        if PLATFORM == "Windows":
            print("       Right-click vpn.py and run as Administrator, or run from an admin terminal.")
        else:
            print("       Run with: sudo python3 vpn.py connect")
        sys.exit(1)

    openvpn = find_openvpn()
    if not openvpn:
        print("ERROR: OpenVPN not found.")
        print("       Download from: https://openvpn.net/community-downloads/")
        sys.exit(1)

    reconnect_attempt = 0

    while True:
        if reconnect_attempt > 0:
            print(f"\n[AUTO-RECONNECT] Attempt {reconnect_attempt} — finding new server...\n")

        servers = fetch_japan_servers()
        if not servers:
            print("No Japan servers found. Retrying in 15s...")
            time.sleep(15)
            reconnect_attempt += 1
            continue

        print(f"Found {len(servers)} servers. Probing reachability (this takes ~4s)...", flush=True)
        reachable, latencies = probe_servers(servers[:30])

        if not reachable:
            print("No reachable servers. Retrying in 15s...")
            time.sleep(15)
            reconnect_attempt += 1
            continue

        reachable = sort_by_cache(reachable)

        cache = load_cache()
        print(f"{len(reachable)} reachable servers found. Connecting to best...\n")
        for s in reachable[:5]:
            entry = cache.get(s["ip"], {})
            wins = entry.get("successes", 0)
            tag = f" [known good x{wins}]" if wins else ""
            print(f"  {s['ip']} | {latencies[s['ip']]}ms | {s['speed']//1_000_000}Mbps{tag}")
        print()

        connected = False
        try:
            for server in reachable[:10]:
                try:
                    ok, _ = try_connect_server(openvpn, server)
                    if ok:
                        connected = True
                        break
                except KeyboardInterrupt:
                    print("\nDisconnected.")
                    return
        except KeyboardInterrupt:
            print("\nDisconnected.")
            return

        if connected:
            # VPN dropped — auto-reconnect
            reconnect_attempt += 1
            print(f"\n[VPN DROPPED] Reconnecting automatically...")
            time.sleep(3)
        else:
            print("\nCould not connect to any reachable server. Retrying in 15s...")
            time.sleep(15)
            reconnect_attempt += 1


def show_cache():
    cache = load_cache()
    if not cache:
        print("No cached servers yet. Cache builds as you connect.")
        return
    print(f"\n{'IP':<18} {'Successes':>10} {'Failures':>9} {'Last Connected'}")
    print("-" * 60)
    for ip, v in sorted(cache.items(), key=lambda x: x[1].get("successes", 0), reverse=True):
        print(f"{ip:<18} {v.get('successes',0):>10} {v.get('failures',0):>9}  {v.get('connected_at', '?')}")


def list_servers():
    servers = fetch_japan_servers()
    if not servers:
        print("No Japan servers found.")
        return

    print(f"\n{'#':<4} {'Host':<35} {'IP':<16} {'Speed':>10} {'Ping':>6} {'Operator'}")
    print("-" * 90)
    for i, s in enumerate(servers[:20]):
        speed_mbps = s["speed"] / 1_000_000
        print(f"{i+1:<4} {s['host']:<35} {s['ip']:<16} {speed_mbps:>8.1f}Mb {s['ping']:>5}ms  {s['operator'][:30]}")


def status():
    try:
        if PLATFORM == "Windows":
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq openvpn.exe"],
                capture_output=True, text=True
            )
            running = "openvpn.exe" in result.stdout
        else:
            result = subprocess.run(["pgrep", "-x", "openvpn"], capture_output=True)
            running = result.returncode == 0

        print("VPN Status: CONNECTED (OpenVPN running)" if running else "VPN Status: DISCONNECTED")
    except Exception as e:
        print(f"Could not check status: {e}")


def disconnect():
    try:
        if PLATFORM == "Windows":
            result = subprocess.run(
                ["taskkill", "/F", "/IM", "openvpn.exe"],
                capture_output=True, text=True
            )
            success = "SUCCESS" in result.stdout
        else:
            result = subprocess.run(["pkill", "-x", "openvpn"], capture_output=True)
            success = result.returncode == 0

        print("Disconnected." if success else "No active VPN connection found.")
    except Exception as e:
        print(f"Error: {e}")


def usage():
    print("""
VPN Gate Japan Connector
========================
Usage:
  python vpn.py connect        Connect to fastest available Japan server
  python vpn.py connect <#>   Connect to server #N from the list
  python vpn.py list           List available Japan servers
  python vpn.py cache          Show cached good/bad servers
  python vpn.py status         Check connection status
  python vpn.py disconnect     Disconnect VPN

Requirements:
  - OpenVPN installed (https://openvpn.net/community-downloads/)
  - Run as Administrator

Note: Servers are provided free by VPN Gate (University of Tsukuba, Japan).
""")


if __name__ == "__main__":
    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help", "help"):
        usage()
    elif args[0] == "connect":
        idx = int(args[1]) - 1 if len(args) > 1 else 0
        connect(server_index=idx)
    elif args[0] == "list":
        list_servers()
    elif args[0] == "cache":
        show_cache()
    elif args[0] == "status":
        status()
    elif args[0] == "disconnect":
        disconnect()
    else:
        print(f"Unknown command: {args[0]}")
        usage()
