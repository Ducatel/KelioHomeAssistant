"""Replay of the Kelio RPC in pure HTTP.

Full validated chain (see FINDINGS.md):

  1. GET  /open/login                       → JSESSIONID + CSRF
  2. POST /open/j_spring_security_check     → authenticated session
  3. PortailBWTService.connect              → portal session
     (the RPC session UUID is issued by the server in portail.jsp)
  4. GlobalBWTService.connect(20, now)      → planning session id (e.g. 4293)
  5. setIdPopulation / validerOuverturePlanning / setPlanning / setIdPersoSalarie
  6. PlanifRessourceBWTService.getDatas     → schedule grid (structured text)

Each RPC: POST /open/bwpDispatchServlet?<epoch_ms>, content-type text/bwp.
BWP encoding is optional (the first connect goes out in clear with the real client).

Usage:
  export $(grep -E '^(USERNAME|PASSWORD)=' .env | tr '\r' ' ')
  KELIO_USER="$USERNAME" KELIO_PASS="$PASSWORD" \
      PYTHONIOENCODING=utf-8 python kelio-replay.py [monday DD/MM/YYYY]

Results: /tmp/kelio_replay/
"""
import asyncio
import os
import re
import sys
import time
import uuid
from datetime import date, timedelta

import aiohttp

if sys.platform == "win32":  # aiodns requires a SelectorEventLoop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

BASE = os.environ.get("KELIO_BASE", "https://xxxxxx.kelio.io")
LOGIN_PAGE = f"{BASE}/open/login"
LOGIN_POST = f"{BASE}/open/j_spring_security_check"
DISPATCH = f"{BASE}/open/bwpDispatchServlet"
SAMPLES = os.path.join(os.path.dirname(__file__), "samples")
OUT = "/tmp/kelio_replay"

USER = os.environ["KELIO_USER"]
PASS = os.environ["KELIO_PASS"]


def _dump_response(label: str, raw: bytes, decoded: str) -> None:
    with open(f"{OUT}/{label}_resp.txt", "wb") as fh:
        fh.write(raw)
    with open(f"{OUT}/{label}_decoded.txt", "w", encoding="utf-8") as fh:
        fh.write(decoded)


DISPATCH_HEADERS = {
    "Accept": "*/*",
    "Cache-Control": "no-cache",
    "Content-Type": "text/plain; charset=utf-8",
    "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT",
    "X-Requested-With": "XMLHttpRequest",
}


# --- text/bwp encoding/decoding (docs/kelio-rpc/FINDINGS.md) ---

def bwp_decode(text: str) -> str:
    if not text.startswith("¤"):
        return text
    n = ord(text[1]) - 48
    h, p = text[:2 + n], text[2 + n:]
    key = [ord(h[2 + i]) - 48 - (i % 11) for i in range(n)]
    return "".join(chr(ord(c) - key[j % len(key)] + (j % 17)) for j, c in enumerate(p))


def bwp_encode(text: str, key: list[int] | None = None) -> str:
    # key capped at 5: the encoded payload stays pure ASCII (char < 128),
    # which removes any encoding ambiguity on the server side.
    key = key or [3, 1, 4, 1, 5]
    header = "¤" + chr(48 + len(key)) + "".join(chr(48 + k + (i % 11)) for i, k in enumerate(key))
    payload = "".join(chr(ord(c) + key[j % len(key)] - (j % 17)) for j, c in enumerate(text))
    return header + payload


def ts_to_pair(ms: int) -> tuple[int, int]:
    """Timestamp ms → signed (high, low) pair as encoded in GWT Long payloads."""
    high = (ms >> 32) & 0xFFFFFFFF
    low = ms & 0xFFFFFFFF
    if high >= 0x80000000:
        high -= 0x100000000
    if low >= 0x80000000:
        low -= 0x100000000
    return high, low


class KelioReplay:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self.rpc_uuid = str(uuid.uuid4())
        self.session_id: int | None = None  # id allocated by the planning connect

    async def dispatch(self, payload: str, label: str, encode: bool = False,
                       referer: str | None = None) -> str:
        now_ms = int(time.time() * 1000)
        headers = {**DISPATCH_HEADERS, "X-KELIO-STAT": f"cst={now_ms}",
                   "Origin": BASE}
        if referer:
            headers["Referer"] = referer
        body = (bwp_encode(payload) if encode else payload).encode("utf-8")
        async with self.session.post(f"{DISPATCH}?{now_ms}", data=body, headers=headers) as resp:
            raw = await resp.read()
            if resp.status != 200:
                print(f"[{label}] HTTP {resp.status} : {raw[:150]}"); raise SystemExit(label)
            os.makedirs(OUT, exist_ok=True)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
            decoded = bwp_decode(text)
            await asyncio.to_thread(_dump_response, label, raw, decoded)
            print(f"[{label}] HTTP {resp.status}, {len(raw)} bytes, decoded {len(decoded)} chars")
            return decoded

    async def login(self) -> None:
        async with self.session.get(LOGIN_PAGE) as resp:
            body = await resp.text()
            assert "Kelio" in body, f"page login inattendue (HTTP {resp.status})"
        csrf = re.search(r'name="_csrf_bodet" value="([^"]+)"', body)
        if not csrf:
            raise SystemExit("token CSRF introuvable")
        async with self.session.post(
            LOGIN_POST,
            data={"ACTION": "ACTION_VALIDER_LOGIN", "username": USER, "password": PASS, "_csrf_bodet": csrf.group(1)},
        ) as resp:
            if "authenticationFailure" in str(resp.url):
                raise SystemExit("login refused")
            # the RPC session UUID is issued by the server in portail.jsp;
            # reusing a random UUID makes every dispatch get rejected (401).
            m_uuid = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                               await resp.text())
            if m_uuid:
                self.rpc_uuid = m_uuid.group(0)
            print("login ✓ ->", resp.url, "| rpc uuid:", self.rpc_uuid)



    async def connect_portail(self) -> None:
        now_ms = int(time.time() * 1000)
        hi, lo = ts_to_pair(now_ms)
        payload = (
            '10,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Long","com.bodet.bwt.portail.serveur.domain.commun.TargetBWT",'
            '"java.lang.Boolean","NULL","java.lang.String",'
            f'"{self.rpc_uuid}","connect",'
            '"com.bodet.bwt.portail.serveur.service.exec.PortailBWTService",'
            f"0,1,2,2,{hi},{lo},3,4,0,4,0,4,0,5,6,7,6,8,6,9"
        )
        await self.dispatch(payload, "01_connect_portail")

    async def connect_planif(self) -> None:
        now_ms = int(time.time() * 1000)
        self.planif_referer = f"{BASE}/open/homepage?ACTION=planif&timestamp={now_ms}"
        hi, lo = ts_to_pair(now_ms)
        payload = (
            '9,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
            '"java.lang.Short","java.lang.Long","NULL","java.lang.String",'
            f'"{self.rpc_uuid}","connect",'
            '"com.bodet.bwt.global.serveur.service.GlobalBWTService",'
            f"0,1,2,2,20,3,{hi},{lo},4,5,6,5,7,5,8"
        )
        decoded = await self.dispatch(payload, "02_connect_planif", referer=self.planif_referer)
        # the planning session id is returned in the response, right after the
        # 600000 constant: "...,600000,1029,<SID>,4,..." (1029 = type ref)
        m = re.search(r"600000,\d+,(\d{2,6})", decoded)
        if not m:
            raise SystemExit("planning session id not found in the connect response")
        self.session_id = int(m.group(1))
        print("  id session planif retenu :", self.session_id)

    def _with_session(self, payload: str) -> str:
        if self.session_id is None:
            raise SystemExit("connect planif pas encore fait")
        return payload.replace("<SID>", str(self.session_id)).replace("<UUID>", self.rpc_uuid)

    async def chain(self, monday: date) -> str:
        d = lambda x: x.strftime("%Y%m%d")
        year = monday.year

        # values taken from the sample (default ANIMA population)
        payloads = {
            "03_setIdPopulation":
                '7,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
                '"java.lang.Integer","java.lang.String","<UUID>","setIdPopulation",'
                '"com.bodet.bwt.global.serveur.service.GlobalBWTService",'
                "0,1,1,2,14,2,<SID>,3,4,3,5,3,6",
            "04_validerOuverturePlanning":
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
                f"{d(monday)},5,13,10,{d(monday)},8,-32768,8,1,8,<SID>,14,15,14,16,14,17",
            "05_setPlanning":
                '8,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
                '"java.lang.Integer","NULL","java.lang.String","<UUID>","setPlanning",'
                '"com.bodet.bwt.gtp.serveur.service.planif.ContextPlanningBWTService",'
                "0,1,3,2,0,2,-2147483648,3,2,<SID>,4,5,4,6,4,7",
            "06_setIdPersoSalarie":
                '7,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
                '"java.lang.Integer","java.lang.String","<UUID>","setIdPersoSalarie",'
                '"com.bodet.bwt.gtp.serveur.service.planif.ContextPlanningBWTService",'
                "0,1,1,2,-41,2,<SID>,3,4,3,5,3,6",
            "07_getDatas":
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
                "1712,1860,3694,3743,3922,4103,4122,4132,4,<SID>,14,15,14,16,14,17",
        }
        decoded = None
        for label, template in payloads.items():
            p = self._with_session(template)
            # the planning-window RPCs go out encoded with the real client
            # (clear text is refused after the connect); the connect stays clear.
            try:
                decoded = await self.dispatch(p, label, encode=True, referer=self.planif_referer)
            except SystemExit:
                print(f"  {label} refused encoded → trying clear text")
                decoded = await self.dispatch(p, label + "_clair", encode=False, referer=self.planif_referer)
        return decoded


async def main() -> None:
    target_monday = None
    if len(sys.argv) > 1:
        dd, mm, yy = sys.argv[1].split("/")
        target_monday = date(int(yy), int(mm), int(dd))
    else:
        today = date.today()
        target_monday = today - timedelta(days=today.weekday())

    jar = aiohttp.CookieJar(unsafe=True)
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(
        cookie_jar=jar, timeout=timeout,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"},
    ) as session:
        rp = KelioReplay(session)
        await rp.login()
        await rp.connect_portail()
        await rp.connect_planif()
        if rp.session_id is None:
            raise SystemExit("planning session id not found in the connect response")
        decoded = await rp.chain(target_monday)

        n_times = len(re.findall(r"\d{2}:\d{2}/\d{2}:\d{2}", decoded))
        print(f"\ngetDatas week {target_monday:%d/%m/%Y}: {len(decoded)} chars, {n_times} time slots")


if __name__ == "__main__":
    asyncio.run(main())
