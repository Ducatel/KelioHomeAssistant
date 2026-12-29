"""Native Kelio RPC client (Bodet BWP) — pure HTTP.

Chain validated against the server (docs/kelio-rpc/FINDINGS.md, kelio-verify.py):

1. GET  /open/login                     → page (HTTP 401 expected) + _csrf_bodet
2. POST /open/j_spring_security_check   → ACTION=ACTION_VALIDER_LOGIN; the HTML of
   the destination page (portail.jsp) contains the RPC session UUID — THE token
   expected in every dispatch (an arbitrary UUID → 401 on the following RPCs).
3. PortailBWTService.connect then GlobalBWTService.connect (clear) → the latter
   returns the planning session SID (regex 600000,<ref>,<SID>).
4. Per week: validerOuverturePlanning → setPlanning → setIdPersoSalarie →
   PlanifRessourceBWTService.getDatas (text/bwp-encoded payloads).
5. The getDatas response is a positional GWT-RPC stream: string table in the
   header, then an array of cells (8 rows × 7 days) where each item carries
   its "HH:MM/HH:MM" ranges, day mentions, image names and raw BTrame patterns.
6. ListSalarieBWTService.getValueForListeSalaries (1 id per call) resolves
   resource id → name: grid ids are NOT employee ids and the batch response
   is not aligned with the requested order.

An employee row = index of their resource id in the grid ÷ 7; days =
columns 0..6 = Monday..Sunday of the requested week.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta
from typing import Any, Self

import aiohttp

from .const import (
    RPC_TIMEOUT_S,
)

_LOGGER = logging.getLogger(__name__)

# time slot encoding in cell items, e.g. "09:00/12:00"
_SLOT_RE = re.compile(r"\d{1,2}:\d{2}/\d{1,2}:\d{2}")
_IMAGE_RE = re.compile(r"\.(?:png|jpe?g|gif|svg)$", re.IGNORECASE)
# Planning/population name present in normal cells, not a day mention.
_PLANNING_LABELS = {"ANIMA"}
_SESSION_ID_RE = re.compile(r"600000,\d+,(\d{2,6})")


class KelioRpcError(Exception):
    """Kelio RPC client error (login, session, unexpected response)."""


class KelioAuthError(KelioRpcError):
    """Kelio refused the credentials or the authenticated session."""


# --- text/bwp encoding/decoding (see docs/kelio-rpc/FINDINGS.md) ---

def bwp_decode(text: str) -> str:
    """Decode a `text/bwp` response (pass-through if already clear)."""
    if not text.startswith("¤"):
        return text
    n = ord(text[1]) - 48
    h, p = text[:2 + n], text[2 + n:]
    key = [ord(h[2 + i]) - 48 - (i % 11) for i in range(n)]
    return "".join(chr(ord(c) - key[j % len(key)] + (j % 17)) for j, c in enumerate(p))


def bwp_encode(text: str, key: list[int] | None = None) -> str:
    """Encode a payload as `text/bwp`; key bounded to 5 to stay pure ASCII."""
    key = key or [3, 1, 4, 1, 5]
    header = "¤" + chr(48 + len(key)) + "".join(
        chr(48 + k + (i % 11)) for i, k in enumerate(key))
    payload = "".join(chr(ord(c) + key[j % len(key)] - (j % 17)) for j, c in enumerate(text))
    return header + payload


def _ts_pair(ms: int) -> tuple[int, int]:
    """Timestamp ms → signed (high, low) pair for GWT Long payloads."""
    high = (ms >> 32) & 0xFFFFFFFF
    low = ms & 0xFFFFFFFF
    if high >= 0x80000000:
        high -= 0x100000000
    if low >= 0x80000000:
        low -= 0x100000000
    return high, low


# --- GWT-RPC stream parsing ---

def _tokenize(payload: str) -> tuple[list[str], list[Any]]:
    """(header table, body) of the stream: quoted strings or integers."""
    tokens: list[tuple[str, Any]] = []
    i, n = 0, len(payload)
    while i < n:
        c = payload[i]
        if c == '"':
            j = i + 1
            while j < n and payload[j] != '"':
                j += 1
            tokens.append(("S", payload[i + 1:j]))
            i = j + 1
        elif c in ", ":
            i += 1
        else:
            j = i
            while j < n and payload[j] not in ',"':
                j += 1
            tok = payload[i:j].strip()
            if tok:
                try:
                    tokens.append(("N", int(tok)))
                except ValueError as err:
                    raise KelioRpcError(f"unexpected non-numeric token: {tok!r}") from err
            i = j
    if not tokens or tokens[0][0] != "N":
        raise KelioRpcError("empty or malformed BWP response")
    count = int(tokens[0][1])  # type: ignore[arg-type]
    if len(tokens) < 1 + count:
        raise KelioRpcError("truncated BWP header table")
    header = [v for ty, v in tokens[1:1 + count]]  # type: ignore[misc]
    return header, [v for _, v in tokens[1 + count:]]  # type: ignore[misc]


def parse_grid_ids(payload: str) -> list[int]:
    """Resource ids of the grid (the `[I` block preceding the cell array).

    Validated body: … ,<marker "[I">,<count>,<ids…>,1,1,1,1,<marker "ARRAY1_…">,
    <number of cells>, …
    """
    header, vals = _tokenize(payload)
    try:
        marker = header.index("[I")
        array_marker = next(i for i, h in enumerate(header) if h.startswith("ARRAY1_"))
    except (ValueError, StopIteration) as err:
        raise KelioRpcError("getDatas response without [I type") from err
    for i, v in enumerate(vals):
        if v == array_marker and vals[i - 4:i] == [1, 1, 1, 1]:
            for p in range(max(i - 5, 0), max(i - 5 - 64, -1), -1):
                if vals[p] == marker:
                    cnt = int(vals[p + 1])  # type: ignore[arg-type]
                    ids = vals[p + 2:p + 2 + cnt]
                    if p + 2 + cnt == i - 4 and len(ids) == cnt \
                            and all(isinstance(x, int) for x in ids):
                        return [int(x) for x in ids]  # type: ignore[arg-type]
                    break
    raise KelioRpcError("grid ids not found in the getDatas response")


def parse_cells(payload: str, monday: date) -> dict[int, list[dict[str, Any]]]:
    """Agenda per resource id from a getDatas response.

    Cells: start pattern `5,6,1`; an item's slots are the values following a
    String-type marker (12) that match "HH:MM/HH:MM" (reference in the header
    table or inline string). Other strings are kept as day mentions, except
    numeric pattern ids and the planning name. Image filenames and raw BTrame
    byte arrays are exposed separately so their visual meaning is not guessed.
    """
    header, vals = _tokenize(payload)

    def string_at(v: Any) -> str | None:
        if isinstance(v, str):
            return v
        if isinstance(v, int) and 0 <= v < len(header) and isinstance(header[v], str):
            return header[v]
        return None

    starts = [k for k in range(len(vals) - 2)
              if vals[k] == 5 and vals[k + 1] == 6 and vals[k + 2] == 1]
    if not starts:
        raise KelioRpcError("no cell in the getDatas response")

    n_days = 7
    rows: dict[int, list[dict[str, Any]]] = {}
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(vals)
        slots: list[str] = []
        mentions: list[str] = []
        icons: list[str] = []
        patterns: list[str] = []
        for k in range(start, end - 1):
            if vals[k] == 12:  # marqueur java.lang.String
                s = string_at(vals[k + 1])
                if not s:
                    continue
                if _SLOT_RE.fullmatch(s):
                    slots.append(s)
                elif s not in _PLANNING_LABELS and not s.isdigit():
                    if _IMAGE_RE.search(s):
                        icons.append(s)
                    else:
                        mentions.append(s)
            elif vals[k] == 14 and isinstance(vals[k + 1], str):
                # [B marker: raw base64-encoded BTrame byte array.
                patterns.append(vals[k + 1])
        row, day = divmod(idx, n_days)
        the_day: dict[str, Any] = {
            "date": (monday + timedelta(days=day)).strftime("%d/%m/%Y"),
            "timeSlots": [],
            "mentions": list(dict.fromkeys(mentions)),
            "icons": list(dict.fromkeys(icons)),
            "patterns": list(dict.fromkeys(patterns)),
        }
        for s in slots:
            begin, finish = s.split("/", 1)
            the_day["timeSlots"].append({"start": begin, "end": finish})
        rows.setdefault(row, []).append(the_day)
    return rows


def parse_planning_resource(payload: str, monday: date, employee_id: int) -> list[dict[str, Any]]:
    """Weekly agenda of the tracked employee, in the agenda_report format.

    Each day also contains ``mentions``, ``icons`` and raw ``patterns`` lists.
    """
    grid_ids = parse_grid_ids(payload)
    if employee_id not in grid_ids:
        raise KelioRpcError(f"employee id {employee_id} missing from grid {grid_ids}")
    rows = parse_cells(payload, monday)
    return rows[grid_ids.index(employee_id)]


def parse_session_id(connect_response: str) -> int:
    """Planning session SID from the GlobalBWTService.connect response."""
    m = _SESSION_ID_RE.search(connect_response)
    if not m:
        raise KelioRpcError("planning session id not found in the connect response")
    return int(m.group(1))


def parse_employee_ids(getids_response: str) -> list[int]:
    """Resource ids of the grid from the getIdSalaries response.

    Validated format: header [BWPResponse, NULL, "[I", …], body
    <null>,<null>,<marker "[I">,<count>,<ids…>.
    """
    header, vals = _tokenize(getids_response)
    try:
        marker = header.index("[I")
    except ValueError as err:
        raise KelioRpcError("getIdSalaries response without [I type") from err
    for i, v in enumerate(vals[:-1]):
        if v == marker and isinstance(vals[i + 1], int) and vals[i + 1] > 0:
            cnt = int(vals[i + 1])  # type: ignore[arg-type]
            ids = vals[i + 2:i + 2 + cnt]
            if len(ids) == cnt and all(isinstance(x, int) for x in ids):
                return [int(x) for x in ids]  # type: ignore[arg-type]
    raise KelioRpcError("employee list not found in the getIdSalaries response")


def parse_rpc_uuid(portail_html: str) -> str:
    """RPC session UUID issued by the server in portail.jsp."""
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                  portail_html)
    if not m:
        raise KelioRpcError("RPC session UUID not found in portail.jsp")
    return m.group(0)


class KelioRpcClient:
    """Kelio RPC session: login, employee resolution, weekly agenda."""

    def __init__(self, kelio_url: str, username: str, password: str,
                 session: aiohttp.ClientSession | None = None) -> None:
        self._base = kelio_url.removesuffix("/open/login").removesuffix("/")
        self._username = username
        self._password = password
        self._session = session
        self._owns_session = session is None
        self.rpc_uuid: str | None = None
        self.session_id: int | None = None
        self._planif_referer: str | None = None

    async def __aenter__(self) -> Self:
        await self._ensure_session()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def _ensure_session(self) -> None:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=RPC_TIMEOUT_S),
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"},
            )

    async def close(self) -> None:
        if self._owns_session and self._session:
            await self._session.close()
            self._session = None

    # --- low level ---

    async def _dispatch(self, payload: str, encode: bool = True,
                        referer: str | None = None) -> str:
        assert self._session is not None
        now_ms = int(time.time() * 1000)
        body = (bwp_encode(payload) if encode else payload).encode("utf-8")
        headers = {
            "Accept": "*/*",
            "Cache-Control": "no-cache",
            "Content-Type": "text/bwp;charset=UTF-8",
            "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self._base,
            "X-KELIO-STAT": f"cst={now_ms}",
        }
        if referer:
            headers["Referer"] = referer
        try:
            async with self._session.post(
                f"{self._base}/open/bwpDispatchServlet?{now_ms}", data=body, headers=headers,
            ) as resp:
                raw = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise KelioRpcError(f"network unreachable: {err}") from err
        if resp.status in (401, 403):
            raise KelioAuthError(f"dispatch refused (HTTP {resp.status})")
        if resp.status != 200:
            raise KelioRpcError(f"dispatch refused (HTTP {resp.status})")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        return bwp_decode(text)

    # --- session sequence ---

    async def login(self) -> None:
        """Login form + RPC UUID extraction (portail.jsp) + connects + SID."""
        assert self._session is not None
        try:
            async with self._session.get(f"{self._base}/open/login") as resp:
                page = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise KelioRpcError(f"network unreachable: {err}") from err
        csrf = re.search(r'name="_csrf_bodet" value="([^"]+)"', page)
        if not csrf:
            raise KelioRpcError("CSRF token not found on the login page")
        try:
            async with self._session.post(
                f"{self._base}/open/j_spring_security_check",
                data={"ACTION": "ACTION_VALIDER_LOGIN", "username": self._username,
                      "password": self._password, "_csrf_bodet": csrf.group(1)},
            ) as resp:
                portail_html = await resp.text()
                login_url = str(resp.url).lower()
                if (
                    resp.status in (401, 403)
                    or "authenticationfailure" in login_url
                    or "authenticationfailure" in portail_html.lower()
                    or "login?error" in login_url
                ):
                    raise KelioAuthError("login refused (credentials or CSRF)")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise KelioRpcError(f"network unreachable: {err}") from err
        self.rpc_uuid = parse_rpc_uuid(portail_html)

        hi, lo = _ts_pair(int(time.time() * 1000))
        connect_portail = (
            '10,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Long","com.bodet.bwt.portail.serveur.domain.commun.TargetBWT",'
            '"java.lang.Boolean","NULL","java.lang.String",'
            f'"{self.rpc_uuid}","connect",'
            '"com.bodet.bwt.portail.serveur.service.exec.PortailBWTService",'
            f"0,1,2,2,{hi},{lo},3,4,0,4,0,4,0,5,6,7,6,8,6,9"
        )
        await self._dispatch(connect_portail, encode=False)

        now_ms = int(time.time() * 1000)
        self._planif_referer = f"{self._base}/open/homepage?ACTION=planif&timestamp={now_ms}"
        hi, lo = _ts_pair(now_ms)
        connect_planif = (
            '9,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Short","java.lang.Long","NULL","java.lang.String",'
            f'"{self.rpc_uuid}","connect",'
            '"com.bodet.bwt.global.serveur.service.GlobalBWTService",'
            f"0,1,2,2,20,3,{hi},{lo},4,5,6,5,7,5,8"
        )
        decoded = await self._dispatch(connect_planif, encode=False,
                                       referer=self._planif_referer)
        self.session_id = parse_session_id(decoded)
        _LOGGER.debug("planning session open: SID %s", self.session_id)

    def _replace_session(self, payload: str) -> str:
        if self.session_id is None or self.rpc_uuid is None:
            raise KelioRpcError("session not initialized (login() required)")
        return payload.replace("<SID>", str(self.session_id)).replace("<UUID>", self.rpc_uuid)

    # --- business RPCs ---

    async def resolve_employee_id(self, name: str, resource_ids: list[int]) -> int:
        """Resource id of the grid for a name (case-insensitive search).

        One getValueForListeSalaries call per candidate id: the response only
        mentions the matching employee.
        """
        assert self._session is not None
        target = name.strip().upper()
        for rid in resource_ids:
            payload = (
                '8,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
                '"java.lang.Integer","[I","java.lang.String","<UUID>","getValueForListeSalaries",'
                '"com.bodet.bwt.gtp.serveur.service.planif.ListSalarieBWTService",'
                f"0,1,2,2,-21,3,1,{rid},2,<SID>,4,5,4,6,4,7"
            )
            decoded = await self._dispatch(self._replace_session(payload),
                                           referer=self._planif_referer)
            if target in decoded.upper():
                return rid
        raise KelioRpcError(f"employee {name!r} not found in the grid")

    async def fetch_agendas(self, mondays: list[date],
                            employee_name: str) -> dict[date, list[dict[str, Any]]]:
        """Agendas {monday: agenda} for each requested week.

        The name is resolved to a resource id during the first week; the
        following weeks reuse the session (period change, like the GWT client).
        """
        await self._ensure_session()
        await self.login()
        # active population (once per session, before the first open)
        await self._dispatch(self._replace_session(
            '7,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Integer","java.lang.String","<UUID>","setIdPopulation",'
            '"com.bodet.bwt.global.serveur.service.GlobalBWTService",'
            "0,1,1,2,14,2,<SID>,3,4,3,5,3,6"), referer=self._planif_referer)

        employee_id: int | None = None
        result: dict[date, list[dict[str, Any]]] = {}
        for monday in mondays:
            payload, grid_ids = await self._fetch_week_raw(monday)
            if employee_id is None:
                employee_id = await self.resolve_employee_id(employee_name, grid_ids)
            result[monday] = parse_planning_resource(payload, monday, employee_id)
        return result

    async def _fetch_week_raw(self, monday: date) -> tuple[str, list[int]]:
        """Period-open subsequence + raw decoded getDatas.

        Returns (getDatas response, grid ids). The id list is obtained through
        getIdSalaries: getDatas with an empty list is refused by the server
        (technical error).
        """
        assert self._session is not None and self.rpc_uuid is not None
        def d(x: date) -> str:
            return x.strftime("%Y%m%d")

        sunday = monday + timedelta(days=6)
        year = monday.year
        sid = self.session_id

        valider = (
            '18,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.FiltrePlanningBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.AjoutExclusionSalariesBWT",'
            '"java.lang.Boolean","NULL",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.FiltrePopulationBWT","[I",'
            '"java.lang.Integer",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeOuvertureBWT",'
            '"com.bodet.bwt.core.type.time.BDate",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeDateDateBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodePaieBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeSemaineBWT",'
            '"java.lang.String","<UUID>","validerOuverturePlanning",'
            '"com.bodet.bwt.gtp.serveur.service.planif.FiltreSalarieBWTService",'
            "0,1,1,2,3,4,1,5,6,5,7,0,7,0,5,5,7,0,5,8,1,7,0,7,0,1,0,4,0,4,0,5,9,8,"
            f"{year},8,1,10,{d(monday)},11,10,{d(monday)},10,{d(monday)},12,8,10,10,"
            f"{d(monday)},5,13,10,{d(sunday)},8,-32768,8,1,8,<SID>,14,15,14,16,14,17"
        )
        set_planning = (
            '8,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Integer","NULL","java.lang.String","<UUID>","setPlanning",'
            '"com.bodet.bwt.gtp.serveur.service.planif.ContextPlanningBWTService",'
            "0,1,3,2,0,2,-2147483648,3,2,<SID>,4,5,4,6,4,7"
        )
        set_perso = (
            '7,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Integer","java.lang.String","<UUID>","setIdPersoSalarie",'
            '"com.bodet.bwt.gtp.serveur.service.planif.ContextPlanningBWTService",'
            "0,1,1,2,-41,2,<SID>,3,4,3,5,3,6"
        )
        getids = (
            '18,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.FiltrePlanningBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.AjoutExclusionSalariesBWT",'
            '"java.lang.Boolean","NULL",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.FiltrePopulationBWT","[I",'
            '"java.lang.Integer",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeOuvertureBWT",'
            '"com.bodet.bwt.core.type.time.BDate",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeDateDateBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodePaieBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.filtre.PeriodeSemaineBWT",'
            '"java.lang.String","<UUID>","getIdSalaries",'
            '"com.bodet.bwt.gtp.serveur.service.planif.FiltreSalarieBWTService",'
            "0,1,1,2,3,4,1,5,6,5,7,0,7,0,5,5,7,0,5,8,1,7,0,7,0,1,0,4,0,4,0,5,9,8,"
            f"{year},8,1,10,{d(monday)},11,10,{d(monday)},10,{d(monday)},12,8,10,10,"
            f"{d(monday)},5,13,10,{d(sunday)},8,-32768,8,1,8,<SID>,14,15,14,16,14,17"
        )
        for template in (valider, set_planning, set_perso, getids):
            decoded = await self._dispatch(self._replace_session(template),
                                           referer=self._planif_referer)
        grid_ids = parse_employee_ids(decoded)
        ids = ",".join(str(x) for x in grid_ids)
        getdatas = (
            '18,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.ressource.param.ParamChargementBWT",'
            '"java.lang.Boolean","java.lang.Integer",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.ressource.param.commun.ParamCelluleBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.ressource.param.commun.ParamPeriodeBWT",'
            '"com.bodet.bwt.core.type.time.BDate",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.ressource.param.commun.ParamPlanningBWT",'
            '"NULL","ENUM",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.commun.TypePlanningBWT",'
            '"com.bodet.bwt.gtp.serveur.domain.planif.commun.TypeVuePlanningBWT","[I",'
            '"java.lang.String","<UUID>","getDatas",'
            '"com.bodet.bwt.gtp.serveur.service.planif.PlanifRessourceBWTService",'
            "0,1,1,2,3,0,4,100,5,4,-41,3,0,3,1,3,1,3,0,3,0,3,0,3,0,3,0,3,0,3,0,3,0,"
            "3,0,3,0,3,0,3,1,3,0,3,1,3,1,3,0,3,0,3,0,3,0,4,0,4,0,4,0,4,0,4,0,6,4,6,4,"
            f"1,7,{d(monday)},4,0,8,4,-2147483648,9,10,11,0,10,12,0,13,8,"
            f"{ids},4,{sid},14,15,14,16,14,17"
        )
        decoded = await self._dispatch(self._replace_session(getdatas),
                                       referer=self._planif_referer)
        return decoded, grid_ids


def monday_of(day: date) -> date:
    """Monday of the week containing day."""
    return day - timedelta(days=day.weekday())
