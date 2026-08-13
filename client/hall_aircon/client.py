"""Hall Aircon (NTU Daikin) API client.

Reversed from Hall Aircon 1.0.12 (sg.daikin.ntu.ntu_mobile, Flutter/Dart AOT).
See docs/worklogs/2026-08-13-0012-hall-aircon-re-api-re.md for the full API map.

Auth: POST auth/login {email, password, fcm_token} -> {token: str}
Every call after that carries  Authorization: Bearer <token>.

Control: POST v2/ac/control with a single key-value body:
    {"power": "0"}   power ON
    {"power": "2"}   power OFF
    {"setpoint": "24"} temperature (stringified int)
    {"fanstep": "3"} fan speed
    {"flap": "1"}    swing
The server acts on the account's *default* aircon (set via ac/default).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

BASE_URL = "https://apintu-prod.daikinpayu.com"

# Values verified live against the API (me.power field matches physical state):
#   me.power == 0  -> aircon physically OFF
#   me.power == 1  -> aircon physically ON
#   (the earlier 0/2 guess from static analysis was wrong: 2 is rejected 422)
POWER_ON = "1"
POWER_OFF = "0"


class HallAirconError(Exception):
    """Raised when the API returns a non-ok status / meta."""


class HallAirconClient:
    def __init__(
        self,
        token: str | None = None,
        base_url: str = BASE_URL,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._http = httpx.Client(timeout=timeout)

    # ---------------------------------------------------------------- auth
    def login(self, email: str, password: str, fcm_token: str = "") -> str:
        """POST auth/login (password channel), store and return the bearer token."""
        data = self._post_public("auth/login", {"email": email, "password": password, "fcm_token": fcm_token})
        token = data.get("token") or (data.get("data") or {}).get("token")
        if not token:
            raise HallAirconError(f"login failed, no token in response: {data}")
        self.token = token
        return token

    def login_student(
        self,
        student_email: str,
        adfs_username: str,
        adfs_password: str,
        fcm_token: str = "",
    ) -> str:
        """Student (Active Directory) login chain, replicated from the app's WebView flow:

        1. POST auth/ad/verify {email}            -> login_url (NTU ADFS start)
        2. GET  login_url                         -> 302 to loginfs.ntu.edu.sg SAML form
        3. POST (UserName, Password, Kmsi, AuthMethod) on the ADFS form
        4. follow 302 chain -> SAMLResponse autosubmit page
        5. POST SAMLResponse to /adfs/saml/postResponse -> 302 to
           /adfs/saml/redirect/<hash>
        6. POST auth/ad/callback {hash, fcm_token} -> data.token

        adfs_username is the Microsoft-tenant UPN, e.g. n1234567a@student.main.ntu.edu.sg
        (student_email is the @e.ntu.edu.sg address).
        """
        import html as _html
        import re as _re

        with httpx.Client(timeout=25.0, follow_redirects=False) as adfs:
            # 1. verify
            v = adfs.post(f"{self.base_url}/auth/ad/verify", json={"email": student_email})
            v.raise_for_status()
            login_url = ((v.json().get("data") or {}).get("login_url")) or ""
            if not login_url:
                raise HallAirconError(f"auth/ad/verify did not return login_url: {v.text[:200]}")
            # 2. start ADFS
            r = adfs.get(login_url)
            assert r.status_code in (301, 302, 303, 307, 308), f"unexpected {r.status_code} from {login_url}"
            url = r.headers["location"]
            # 3. submit credentials on the ADFS form
            r = adfs.post(
                url,
                data={
                    "UserName": adfs_username,
                    "Password": adfs_password,
                    "Kmsi": "false",
                    "AuthMethod": "FormsAuthentication",
                },
            )
            # 4. follow redirects until the SAMLResponse autosubmit page
            for _ in range(8):
                if r.status_code in (301, 302, 303, 307, 308):
                    url = r.headers["location"]
                    if not url.startswith("http"):
                        url = f"https://loginfs.ntu.edu.sg{url}"
                    r = adfs.get(url)
                else:
                    break
            m = _re.search(r'name="SAMLResponse" value="([^"]+)"', r.text)
            if not m:
                raise HallAirconError(f"no SAMLResponse in ADFS reply: {r.text[:200]}")
            saml = _html.unescape(m.group(1))
            # 5. post the assertion back to the Daikin SP
            r = adfs.post(f"{self.base_url}/adfs/saml/postResponse", data={"SAMLResponse": saml})
            assert r.status_code in (301, 302, 303, 307, 308), f"postResponse -> {r.status_code}"
            redirect_url = r.headers["location"]
            prefix = f"{self.base_url}/adfs/saml/redirect/"
            if not redirect_url.startswith(prefix):
                raise HallAirconError(f"unexpected redirect after SAML post: {redirect_url}")
            ad_hash = redirect_url[len(prefix):]
            # 6. exchange hash for token
            data = self._post_public(
                "auth/ad/callback", {"hash": ad_hash, "fcm_token": fcm_token}
            )
        token = data.get("token") or (data.get("data") or {}).get("token")
        if not token:
            raise HallAirconError(f"auth/ad/callback failed, no token: {data}")
        self.token = token
        return token

    def logout(self) -> dict[str, Any]:
        return self._post("auth/logout", {})

    # ----------------------------------------------------------------- me
    def get_me(self) -> dict[str, Any]:
        """GET me -> user info incl. aircon list."""
        return self._get("me")

    def get_aircons(self) -> list[dict[str, Any]]:
        me = self.get_me()
        data = me.get("data") or {}
        ac = data.get("aircon") or []
        return ac if isinstance(ac, list) else [ac]

    # -------------------------------------------------------------- pairing
    def pair(self, code: str) -> dict[str, Any]:
        """Bind an aircon using the QR/printed code."""
        return self._post("ac/pair", {"code": code})

    def set_default(self, code: str) -> dict[str, Any]:
        """Set the default aircon that v2/ac/control acts on."""
        return self._post("ac/default", {"code": code})

    # -------------------------------------------------------------- control
    def control(self, key: str, value: Any) -> dict[str, Any]:
        """Raw control: body is {key: str(value)} exactly like the app."""
        return self._post("v2/ac/control", {key: str(value)})

    def power(self, on: bool) -> dict[str, Any]:
        return self.control("power", POWER_ON if on else POWER_OFF)

    def power_on(self) -> dict[str, Any]:
        return self.power(True)

    def power_off(self) -> dict[str, Any]:
        return self.power(False)

    def set_temperature(self, celsius: int | float) -> dict[str, Any]:
        return self.control("setpoint", celsius)

    def set_fanstep(self, step: int) -> dict[str, Any]:
        return self.control("fanstep", step)

    def set_flap(self, flap: int) -> dict[str, Any]:
        return self.control("flap", flap)

    # -------------------------------------------------------------- history
    def usage_history(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        return self._get(f"usage/history?limit={limit}&offset={offset}")

    # -------------------------------------------------------------- internals
    def _headers(self) -> dict[str, str]:
        if not self.token:
            raise HallAirconError("not logged in: call login() or pass token= to the client")
        return {"authorization": f"Bearer {self.token}"}

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/{path}"
        resp = self._http.post(url, headers=self._headers(), json=body)
        return self._decode(resp, url)

    def _post_public(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """POST without auth headers (auth/login etc.)."""
        url = f"{self.base_url}/{path}"
        resp = self._http.post(url, json=body)
        return self._decode(resp, url)

    def _get(self, path: str) -> dict[str, Any]:
        url = f"{self.base_url}/{path}"
        resp = self._http.get(url, headers=self._headers())
        return self._decode(resp, url)

    def _decode(self, resp: httpx.Response, url: str) -> dict[str, Any]:
        try:
            payload = resp.json()
        except json.JSONDecodeError:
            payload = {"raw": resp.text[:500]}
        if resp.status_code >= 400:
            raise HallAirconError(f"HTTP {resp.status_code} from {url}: {payload}")
        meta = payload.get("meta") if isinstance(payload, dict) else None
        if isinstance(meta, dict) and "status" in meta:
            if str(meta.get("status")) not in ("0", "1", "200", "true", "success"):
                raise HallAirconError(f"API error from {url}: {payload}")
        return payload


def login_and_save(email: str, password: str, token_file: str) -> str:
    """Login and persist the token to a file (avoids re-login for schedulers)."""
    client = HallAirconClient()
    token = client.login(email, password)
    with open(token_file, "w") as f:
        f.write(token)
    return token


def load_token(token_file: str) -> str | None:
    try:
        with open(token_file) as f:
            token = f.read().strip()
        return token or None
    except FileNotFoundError:
        return None


def token_age_seconds(token_file: str) -> float:
    import os

    try:
        return time.time() - os.path.getmtime(token_file)
    except FileNotFoundError:
        return float("inf")
