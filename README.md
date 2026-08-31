# hall-aircon

Command-line client for the **NTU Hall Aircon** app (`sg.daikin.ntu.ntu_mobile`, a Daikin Flutter app used in NTU Singapore halls). It is a pure-HTTP Python client for the app's official API, with one-shot control commands, a daily scheduler, and a couple of temperature-experiment tools.

> ⚠️ This tool calls the app's own official API. It does **not** bypass billing or quotas — whether turning on the AC costs money and whether your balance is sufficient is decided entirely by the server, exactly as in the app.

中文文档：[README.zh-CN.md](./README.zh-CN.md)

## Features

- Login (student SSO or plain email/password channel), token persisted to disk
- One-shot control: power, temperature, fan speed, swing
- Daily scheduler (e.g. auto on at 07:30, off at 23:00)
- Status / balance / usage history / pairing / default-AC management
- Bonus tools: temperature experiment and a hysteresis thermostat

## Install

Requirements: Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Chr0mium24/hall-aircon.git
cd hall-aircon/client
uv sync
```

The CLI entry point is `hall-aircon`; run it through uv (`uv run hall-aircon ...`) or activate the venv first.

## Login

A token is required for everything except `login`. It is saved to `~/.hall_aircon_token` (override with `--token-file PATH` or the `HALL_AIRCON_TOKEN_FILE` env var).

### Channel 1: NTU student SSO (default)

NTU students log in through the NTU ADFS / SAML flow, exactly like the app's WebView:

```bash
uv run hall-aircon login YOUR_EMAIL@e.ntu.edu.sg
# Password: ********   (prompted interactively)
```

or non-interactively:

```bash
uv run hall-aircon login YOUR_EMAIL@e.ntu.edu.sg --password 'your-password'
```

The password can also come from the `HALL_AIRCON_PASSWORD` env var.

### Channel 2: plain email + password

If your account uses the plain password channel instead of student SSO:

```bash
uv run hall-aircon login your@email.com --password 'your-password' --password-channel
```

### Token expiry

If the API starts returning auth errors, just log in again — the new token overwrites the old file.

## Usage

```bash
# Who am I + my AC units (find the `code` of your aircon, check default/status)
uv run hall-aircon me

# Compact one-liner status
uv run hall-aircon status
uv run hall-aircon balance
uv run hall-aircon history --limit 10

# One-shot control (acts on your default AC, see below)
uv run hall-aircon power on
uv run hall-aircon power off
uv run hall-aircon temp 24
uv run hall-aircon fan 3
uv run hall-aircon flap 1

# Pair / switch the default AC (use the `code` shown by `me`)
uv run hall-aircon pair <AC-CODE>
uv run hall-aircon default <AC-CODE>

# Daily schedule (runs in the foreground; Ctrl+C to stop)
uv run hall-aircon schedule --at "07:30 on" --at "23:00 off" --at "12:00 temp:26"

# Logout (invalidates the token server-side and deletes the local file)
uv run hall-aircon logout
```

Schedule actions: `on`, `off`, `temp:26`, `fan:3`, `flap:1`. For long-running schedules, run under `nohup`, launchd, or systemd.

### LAN web panel

Start a LAN-only control panel with a temperature chart and a smart thermostat:

```bash
uv run hall-aircon web --host 0.0.0.0 --port 8080
```

Then open `http://<raspberry-pi>:8080`. The panel refreshes status every 30 s and samples temperature in the background at a configurable interval (default 60 s). Thermostat rules:

- **Active window**: control decisions only run inside the configured daily time window (overnight windows supported, e.g. 22:00–07:00; equal times = all day). When the window ends, the AC is shut down if the thermostat started it; manual sessions are left untouched
- **Hysteresis band**: room temp ≥ target + hysteresis turns the AC on (cooling to the setpoint), temp ≤ target − hysteresis turns it off
- **Two-sided debounce**: `min on` / `min off` minutes suppress opposite actions after every switch, preventing rapid cycling

Config values are validated server-side and thermostat state (last action, timestamps) is persisted to `web-config.json` so debouncing survives restarts. The panel has no extra auth layer — keep it on a trusted LAN.

### Experiment tools

```bash
# Temperature experiment: AC on at a setpoint, sample room temp, auto off, plot
uv run hall-aircon experiment --minutes 10 --setpoint 22

# Hysteresis thermostat: keep the room at a target temp by cycling the AC
uv run hall-aircon thermostat --target 28 --setpoint 22

# Plot a thermostat CSV log
uv run hall-aircon plot data/thermostat.csv
```

## API

All commands talk to `https://apintu-prod.daikinpayu.com`. See [docs/api.md](docs/api.md) for the full endpoint reference.

## FAQ

- **Login fails with "Invalid value"** — the server validates that the email exists in its system; `fcm_token` is optional (verified).
- **Control commands fail** — run `hall-aircon me` and make sure your AC is paired, set as default (`default_account`), and `status` is online.
- **Token expired** — re-run `hall-aircon login` (tokens are stored in `~/.hall_aircon_token`).

## Disclaimer

Independent reverse-engineering project for personal use and education. Not affiliated with or endorsed by NTU or Daikin. Use at your own risk.

## License

[MIT](LICENSE)
