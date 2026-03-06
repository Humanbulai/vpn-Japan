# VPN Gate Japan Connector

A free, zero-subscription VPN CLI tool for Windows that connects you to Japan servers using the [VPN Gate](https://www.vpngate.net) public relay service — a volunteer-run project by the University of Tsukuba, Japan.

No accounts. No credit cards. No servers to maintain.

---

## Features

- **Automatic server discovery** — fetches live Japan servers from VPN Gate's public API
- **Parallel reachability probing** — TCP-pings up to 30 servers simultaneously in ~4 seconds, skipping dead ones instantly
- **Smart server cache** — remembers which servers have worked before and tries them first on every future connection
- **Auto-reconnect** — if the VPN drops unexpectedly, it automatically finds and connects to the next best server
- **IP verification** — displays your Japan IP address and city after connecting
- **One-click launch** — included `.bat` file auto-elevates to admin and connects with a double-click
- **No dependencies** — pure Python standard library, no pip installs required

---

## Requirements

- **Python 3.8+**
- **OpenVPN 2.6+**

| Platform | Python | OpenVPN |
|---|---|---|
| Windows 10/11 | [python.org](https://www.python.org/downloads/) | [openvpn.net](https://openvpn.net/community-downloads/) |
| macOS | Pre-installed or [python.org](https://www.python.org/downloads/) | `brew install openvpn` |
| Linux (Debian/Ubuntu) | Pre-installed | `sudo apt install openvpn` |
| Linux (Fedora/RHEL) | Pre-installed | `sudo dnf install openvpn` |

> **Windows:** During OpenVPN install, make sure **TAP-Windows Adapter** and **OpenVPN Service** are checked.

---

## Installation

1. Clone the repo:
   ```
   git clone https://github.com/Humanbulai/vpn-japan.git
   cd vpn-japan
   ```

2. Install OpenVPN for your platform (see table above).

3. That's it. No pip installs needed — pure Python standard library.

---

## Usage

### One-click (recommended)

**Windows:** Double-click **`connect_japan.bat`** — auto-elevates to admin and connects.

**macOS / Linux:**
```bash
chmod +x connect_japan.sh
./connect_japan.sh
```

---

### Command line

**Windows:** Run from an admin terminal (right-click Command Prompt → Run as administrator).

**macOS / Linux:** Prefix with `sudo`.

```
# Windows (admin terminal)
python vpn.py connect

# macOS / Linux
sudo python3 vpn.py connect
```
Connect to the best available Japan server. Tries cached known-good servers first, then probes live servers by latency.

```
python vpn.py connect 3
```
Connect to server #3 from the `list` output.

```
python vpn.py list
```
Fetch and display up to 20 live Japan servers sorted by speed.

```
python vpn.py cache
```
Show your local server cache — which IPs have worked, how many times, and when they last connected.

```
python vpn.py status
```
Check if a VPN connection is currently active.

```
python vpn.py disconnect
```
Kill the active VPN connection.

---

## How It Works

### 1. Server Discovery
On each `connect`, the tool fetches the live VPN Gate server list from:
```
https://www.vpngate.net/api/iphone/
```
This returns a CSV of all volunteer relay servers worldwide. The tool filters for Japan (`CountryShort == JP`) and sorts by advertised speed.

### 2. Reachability Probing
Rather than blindly trying each server one by one (which would take minutes), up to 30 servers are TCP-pinged **in parallel** on ports 443, 1194, and 1195. Only reachable servers are attempted. This takes about 4 seconds flat.

### 3. Smart Caching
Every connection attempt is recorded locally in `server_cache.json`:
- **Success** → increments the server's success count, updates last-connected timestamp
- **Failure** → increments the failure count

On the next run, servers are scored:
```
score = (successes × 2) - failures
```
Higher-scored servers move to the front of the queue. Cache entries older than **7 days** are automatically purged, since VPN Gate servers change frequently.

### 4. Config Patching
VPN Gate provides OpenVPN configs encoded in base64. Before connecting, the tool patches each config to:
- Force **TCP protocol on port 443** (more reliable through firewalls than UDP 1194)
- Add `data-ciphers AES-128-CBC:AES-256-CBC:AES-128-GCM:AES-256-GCM` to fix cipher negotiation with OpenVPN 2.7+

### 5. Auto-Reconnect
After a successful connection is established, the tool monitors the OpenVPN process. If it exits unexpectedly (server went down, network blip, etc.), it immediately re-runs the full discovery → probe → connect cycle without any user input.

---

## File Structure

```
vpn-japan/
├── vpn.py               # Main CLI script
├── connect_japan.bat    # One-click admin launcher
├── server_cache.json    # Auto-generated, tracks server history
└── configs/             # Auto-generated, stores patched .ovpn files
```

> `server_cache.json` and `configs/` are created automatically on first run. You can safely delete them to reset all state.

---

## Example Output

```
Fetching Japan servers from VPN Gate...
Found 44 servers. Probing reachability (this takes ~4s)...
13 reachable servers found. Connecting to best...

  219.100.37.121 | 107ms | 382Mbps [known good x4]
  219.100.37.203 | 108ms | 395Mbps [known good x2]
  219.100.37.178 | 109ms | 379Mbps
  219.100.37.170 | 114ms | 334Mbps
  219.100.37.105 | 116ms | 379Mbps

  Trying 219.100.37.121 (382Mbps)...

[CONNECTED] Japan VPN active! (server: 219.100.37.121, connected 5x total)
Checking your IP...
Your IP : 219.100.37.121
Location: Tokyo, JP

Press Ctrl+C to disconnect.
```

---

## Troubleshooting

**"OpenVPN requires administrator privileges"**
Run the terminal as Administrator, or use the included `connect_japan.bat`.

**"OpenVPN not found"**
Install OpenVPN from [openvpn.net/community-downloads](https://openvpn.net/community-downloads/). The installer must place `openvpn.exe` in `C:\Program Files\OpenVPN\bin\`.

**All servers fail / "Could not connect to any reachable server"**
VPN Gate servers are volunteer-run and go offline randomly. Try again in a few minutes — the server list refreshes on every run.

**Connection is slow**
The servers are free public relays. For better speed, run `python vpn.py list` and use `python vpn.py connect <#>` to try a server with higher Mbps.

**dco connect error / semaphore timeout**
Already handled automatically — the tool passes `--disable-dco` to OpenVPN to bypass the DCO kernel driver issue on OpenVPN 2.7.

---

## Notes & Limitations

- VPN Gate servers are **volunteer-run home and academic connections** — availability and speed vary
- Japan servers on VPN Gate are plentiful (University of Tsukuba is based in Japan)
- This tool is **Windows only** — the admin check and process management use Windows APIs
- All traffic is encrypted via OpenVPN (AES-128/256-CBC or AES-128/256-GCM)
- VPN Gate logs are subject to [VPN Gate's privacy policy](https://www.vpngate.net/en/about_abuse.aspx) — this is an academic project, not a zero-log commercial VPN

---

## License

MIT
