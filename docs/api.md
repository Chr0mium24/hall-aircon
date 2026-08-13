# Hall Aircon API reference

Reversed from Hall Aircon 1.0.12 (`sg.daikin.ntu.ntu_mobile`, Flutter/Dart AOT)
via static analysis, then verified against the live API.

- Base URL: `https://apintu-prod.daikinpayu.com`
- Auth: every request except the auth endpoints carries
  `authorization: Bearer <token>`.

## Endpoints

| Endpoint | Method | Body | Notes |
|---|---|---|---|
| `auth/login` | POST | `{"email", "password", "fcm_token"?}` | Login, returns `token` |
| `auth/logout` | POST | `{}` | Logout (invalidates the token) |
| `auth/ad/verify` | POST | `{"email"}` | Student SSO email check, returns `login_url` |
| `auth/ad/callback` | POST | `{"hash", "fcm_token"}` | Student SSO callback, returns `token` |
| `password/recovery` | POST | `{"email"}` | Password recovery |
| `me` | GET | — | User info + aircon list |
| `ac/pair` | POST | `{"code"}` | Bind an aircon by code |
| `ac/default` | POST | `{"code"}` | Set the default aircon |
| `v2/ac/control` | POST | single key-value pair, see below | Aircon control |
| `usage/history` | GET | query `limit`/`offset` | Usage history |
| `app-config/*` | GET | — | Temp limits, exchange rate, versions, etc. |

## `v2/ac/control` bodies

The body is exactly one key-value pair (stringified values), matching the app
byte-for-byte:

| Action | Body |
|---|---|
| Power on | `{"power": "1"}` |
| Power off | `{"power": "0"}` |
| Set temperature | `{"setpoint": "24"}` |
| Fan speed | `{"fanstep": "3"}` |
| Swing | `{"flap": "1"}` |

Notes:

- `power` values are `"1"` (on) / `"0"` (off), verified live — the `me`
  response's `power` field matches the physical state (`0` = off, `1` = on).
  A `"2"` value is rejected with 422.
- The control body contains **no aircon ID** — the server acts on the
  account's *default* aircon (set via `ac/default`). Each account has one.
- The server enforces allowed ranges (e.g. temperature min/max) from its
  `app-config` endpoints.
- **There is no mode control.** A full sweep of the app's decompiled code
  found only these four keys; `mode` exists solely as a read-only field in
  the `me` response (e.g. `cool`/`dry`/`fan_only`). Operating mode cannot be
  changed via the API the app uses.
- `fanstep`/`flap` control values (`"3"`, `"1"` above) come from static
  analysis — the `me` response reports them as letters (`H`, `S`, …), so the
  exact accepted values should be confirmed against a live unit once.

## Auth flows

### Password channel

```
POST auth/login {"email", "password", "fcm_token": ""}
  -> {"token": "<jwt>", ...}
```

`fcm_token` (Firebase Messaging token) is optional in practice — an empty
string works. The server returns 422 "Invalid value" unless the email exists
in its system.

### Student SSO (Active Directory / ADFS SAML)

Replicates the app's WebView flow:

1. `POST auth/ad/verify {"email"}` → `data.login_url`
2. `GET login_url` → 302 to `loginfs.ntu.edu.sg` SAML form
3. `POST` (`UserName`, `Password`, `Kmsi`, `AuthMethod`) on the ADFS form
4. Follow the 302 chain to the SAMLResponse auto-submit page
5. `POST` `SAMLResponse` to `/adfs/saml/postResponse` → 302 to
   `/adfs/saml/redirect/<hash>`
6. `POST auth/ad/callback {"hash", "fcm_token": ""}` → `data.token`

The CLI does all of this in `HallAirconClient.login_student()`.

## Response shape

Responses are JSON with `data`, `meta` (and a top-level `token` on login).
`meta.status` is `"0"`/`"1"`/`"200"`/`"true"`/`"success"` on success; anything
else raises `HallAirconError`. Non-2xx HTTP codes also raise
`HallAirconError`.

## Client API

The Python client mirrors the endpoints one-to-one
(`client/hall_aircon/client.py`):

```python
from hall_aircon.client import HallAirconClient

c = HallAirconClient()                       # or HallAirconClient(token=...)
token = c.login_student("me@e.ntu.edu.sg", "me@e.ntu.edu.sg", "password")
c.power(True)                                # on
c.set_temperature(24)
c.set_fanstep(3)
c.set_flap(1)
c.get_me() / c.get_aircons()
c.pair(code) / c.set_default(code)
c.usage_history(limit=20)
```

Token helpers: `login_and_save()`, `load_token()`, `token_age_seconds()`.
