# NetScope

**See your network. Understand everything.**

NetScope is a self-hosted network inventory and discovery service for networks
you own or are explicitly authorized to administer. It provides a FastAPI
backend, a persistent SQLite device inventory, local interface information,
and bounded asynchronous discovery scans.

## Current capabilities

- Device inventory CRUD with IPv4/IPv6 address validation.
- Dashboard counts sourced from SQLite.
- Local machine interface, IPv4, subnet, operational state, and available MAC
  information through `psutil`.
- Authorized IPv4 discovery on explicitly supplied private or link-local CIDRs.
- ICMP and conservative TCP reachability checks, reverse DNS, and local
  ARP/neighbour-table lookup.
- Persistent scan history, progress counters, scan result evidence, and
  cancellation.
- Optional continuous availability monitoring with persisted latency and
  status-observation history.

The React/Vite frontend remains a separate work in progress.

## Requirements and setup

- Python 3.11 or newer.
- Windows or Linux; macOS is supported for interface discovery and TCP probes.
- The backend dependencies listed in `backend/requirements.txt`.

### Windows

```powershell
cd backend
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

### Linux

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

By default, SQLite is stored at `backend/netscope.db`. Override the location
with `NETSCOPE_DATABASE_PATH`. Discovery behavior can be tuned with
`NETSCOPE_DISCOVERY_TIMEOUT_SECONDS`, `NETSCOPE_DISCOVERY_MAX_CONCURRENCY`,
and `NETSCOPE_DISCOVERY_TCP_PORTS` (a JSON list, for example
`[22,80,443]`). The defaults are 0.75 seconds, 24 concurrent hosts, and TCP
ports 22, 80, and 443; configuration is validated and bounded.

Monitoring settings are configurable through `NETSCOPE_MONITORING_ENABLED`
(default `false`), `NETSCOPE_MONITORING_INTERVAL_SECONDS` (60),
`NETSCOPE_MONITORING_TIMEOUT_SECONDS` (0.75),
`NETSCOPE_MAXIMUM_CONCURRENT_CHECKS` (24), and
`NETSCOPE_CONSECUTIVE_FAILURES_BEFORE_OFFLINE` (3). These values seed the
monitoring settings row on first startup. Changes made through the settings
API persist in SQLite and take effect without restarting the worker.

## Network authorization and scan restrictions

Only scan a network when you own it or have explicit authorization to
administer it. The scan endpoint requires a CIDR in the request body; it never
selects a network automatically.

For safety, discovery currently:

- Accepts only explicit IPv4 CIDRs contained in RFC1918 private space or the
  IPv4 link-local range.
- Rejects public ranges, IPv6, malformed CIDRs, and networks larger than `/24`.
- Checks usable host addresses only and uses a configurable concurrency cap,
  per-probe timeout, and small TCP port list.
- Does not perform stealth scans, exploitation, credential attacks, or
  vulnerability checks.
- Records only positive reachability evidence. A missed ICMP/TCP response is
  not treated as proof that an existing device is offline.

Reachability evidence is returned per observation (`icmp` or `tcp:<port>`).
ICMP-only hosts receive high confidence; hosts confirmed through TCP receive
medium confidence. Hostnames and MAC addresses are nullable and are included
only when reverse DNS or the local neighbour table provides them. Device type
remains `unknown` unless a user changes it.

## Continuous monitoring

The FastAPI lifespan starts one in-process worker. It loads known devices from
the repository, reuses the discovery engine's asynchronous ICMP and TCP probe
utilities, and limits concurrent checks according to the active settings. A
cycle completes before the next interval begins; settings changes wake the
worker. The worker is enabled explicitly and defaults to disabled to avoid
unexpected network checks. Network operations are mocked in automated tests.

A positive check records measured latency, marks the device online, resets its
failure count, and updates `last_seen`. A missed check is recorded without
inventing latency or immediately marking an online device offline. After the
configured consecutive-failure threshold, a previously online device becomes
offline. Devices with unknown status remain unknown until a positive check
provides evidence. Every check is stored as an observation; the
`status_changed` field identifies actual transitions so repeated same-status
observations do not appear as duplicate transitions.

Availability uses observations in the requested rolling window. A successful
check has a measured latency and no failure reason; a failed check has a
failure reason. Availability is `successful checks / (successful + failed checks) * 100`.
Mean/min/max latency use successful measured checks only.
When a window has no classified observations, availability and latency
statistics are `null`, not a fabricated 0%. Deleting a device cascades to its
status history; the failure counter is part of the device row. Historical rows
are not retained after device deletion.

## API

The backend serves OpenAPI documentation at `http://127.0.0.1:8000/docs`.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Check API and database connectivity |
| `GET` | `/api/network/interfaces` | Local machine interfaces, not remote devices |
| `POST` | `/api/discovery/scan` | Start an asynchronous scan; body: `{"network_cidr":"192.168.1.0/24"}` |
| `GET` | `/api/discovery/status` | Read current active-scan state and progress |
| `GET` | `/api/discovery/history` | Paginated scan history |
| `GET` | `/api/discovery/history/{scan_id}` | Read scan status and discovery evidence |
| `POST` | `/api/discovery/cancel/{scan_id}` | Cancel an active scan |
| `GET` | `/api/monitoring/status` | Read worker and latest cycle status |
| `GET` | `/api/monitoring/history` | Paginated observations; supports `start`, `end`, and `transitions_only` |
| `GET` | `/api/monitoring/devices/{device_id}/history` | Paginated device observations |
| `GET` | `/api/monitoring/devices/{device_id}/latency` | Paginated successful latency samples |
| `GET` | `/api/monitoring/availability?window=24h` | Overall and per-device availability (`24h`, `7d`, or `30d`) |
| `GET` | `/api/settings/monitoring` | Read monitoring settings |
| `PUT` | `/api/settings/monitoring` | Validate and persist monitoring settings |
| `GET` | `/api/devices` | List, filter, search, and sort inventory |
| `POST` | `/api/devices` | Create an inventory device |
| `GET` | `/api/devices/{device_id}` | Read a device |
| `PATCH` | `/api/devices/{device_id}` | Update a device |
| `DELETE` | `/api/devices/{device_id}` | Delete a device |
| `GET` | `/api/dashboard/summary` | Read device status counts |

Scan creation responds with `202 Accepted` and a scan ID. Scans are serialized:
while one is pending or running, another request receives `409 Conflict`.
Discovery workers are managed by the FastAPI application lifespan and are
cancelled during graceful shutdown.

## Platform notes

- Windows uses the system `ping` utility and `arp` cache where available.
- Linux uses `ping`, `ip neigh` (or `arp` when available), and `psutil`.
- macOS interface details and TCP checks are available; system `ping` option
  behavior and neighbour-table utilities can differ. TCP evidence remains
  available if ICMP is unavailable.
- Firewalls, host settings, and routing can block ICMP or TCP checks. No
  response is therefore inconclusive.
- MAC addresses are generally available only for neighbours on the local link.
- Discovery background tasks are in-process. Run one Uvicorn worker for
  reliable scan cancellation and lifecycle management.
- Monitoring also runs in-process, does not overlap cycles, and is stopped
  gracefully with the FastAPI lifespan. Use one Uvicorn worker so settings,
  discovery locks, and monitoring lifecycle remain coordinated.

## Testing

Tests use isolated temporary SQLite databases and mocked discovery probes; they
do not perform network scans.

```powershell
cd backend
.venv\Scripts\Activate.ps1
python -m ruff check app tests
python -m compileall -q app tests
python -m pytest -q
```
