"""Kelio RPC verification — single reusable file (no shell one-liners).

Modes:
  python kelio-verify.py full      — full network chain: login → connects →
                                     getDatas → ListSalarieBWTService (name→id) →
                                     schedule of the tracked employee.
  python kelio-verify.py probe     — probes on the remaining client uncertainties.
  python kelio-verify.py client    — validates custom_components/kelio/kelio_rpc.py
                                     against the real server.
  python kelio-verify.py samples   — parses the weekly samples saved by full,
                                     without contacting the server.

Credentials: env vars KELIO_USER / KELIO_PASS (never in the code); the script
also loads .env and accepts LOGIN / PASSWORD aliases. URL: KELIO_BASE (default:
https://xxxxxx.kelio.io) ; tracked employee: KELIO_SALARIE.
"""
import asyncio
import os
import re
import sys
import time
from datetime import date, timedelta

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import importlib.util


def _load_dotenv() -> None:
    """Load local configuration without ever printing credentials."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env_path = os.path.join(root, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)

    aliases = {
        "KELIO_USER": ("LOGIN", "KELIO_LOGIN", "USERNAME"),
        "KELIO_PASS": ("PASSWORD", "KELIO_PASSWORD", "PASS"),
        "KELIO_BASE": ("KELIO_URL", "URL", "BASE"),
        "KELIO_SALARIE": ("SALARIE", "EMPLOYEE", "EMPLOYEE_NAME"),
    }
    for target, sources in aliases.items():
        if os.environ.get(target):
            continue
        for source in sources:
            if os.environ.get(source):
                os.environ[target] = os.environ[source]
                break
    if os.environ.get("KELIO_BASE"):
        os.environ["KELIO_BASE"] = os.environ["KELIO_BASE"].removesuffix(
            "/open/login").removesuffix("/")


_load_dotenv()

_spec = importlib.util.spec_from_file_location(
    "kelio_replay", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kelio-replay.py"))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

BASE = os.environ.get("KELIO_BASE", "https://xxxxxx.kelio.io")
DISPATCH = f"{BASE}/open/bwpDispatchServlet"
RESOURCE_IDS = [1712, 1860, 3694, 3743, 3922, 4103, 4122, 4132]


def _read_getdatas() -> str:
    with open(f"{_mod.OUT}/07_getDatas_decoded.txt", encoding="utf-8") as fh:
        return fh.read()


def _write_week_sample(week: date, payload: str) -> str:
    """Keep each weekly response instead of overwriting the previous one."""
    os.makedirs(_mod.OUT, exist_ok=True)
    path = os.path.join(_mod.OUT, f"07_getDatas_decoded_{week.isoformat()}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(payload)
    return path


def bwp_decode(text: str) -> str:
    if not text.startswith("¤"):
        return text
    n = ord(text[1]) - 48
    h, p = text[:2 + n], text[2 + n:]
    key = [ord(h[2 + i]) - 48 - (i % 11) for i in range(n)]
    return "".join(chr(ord(c) - key[j % len(key)] + (j % 17)) for j, c in enumerate(p))


def bwp_encode(text: str, key: list[int] | None = None) -> str:
    return _mod.bwp_encode(text, key)


async def dispatch_raw(session: aiohttp.ClientSession, payload: str, sid: str | None,
                       referer: str, encode: bool = True) -> str:
    """Sends a dispatch and returns the decoded response (raises SystemExit if != 200)."""
    now_ms = int(time.time() * 1000)
    body = (bwp_encode(payload) if encode else payload).encode("utf-8")
    headers = {
        "Accept": "*/*", "Cache-Control": "no-cache",
        "Content-Type": "text/bwp;charset=UTF-8",
        "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT",
        "X-Requested-With": "XMLHttpRequest", "Origin": BASE,
        "X-KELIO-STAT": f"cst={now_ms}", "Referer": referer,
    }
    async with session.post(f"{DISPATCH}?{now_ms}", data=body, headers=headers) as resp:
        raw = await resp.read()
        if resp.status != 200:
            raise SystemExit(f"dispatch HTTP {resp.status} : {raw[:120]!r}")
        try:
            return bwp_decode(raw.decode("utf-8"))
        except UnicodeDecodeError:
            return bwp_decode(raw.decode("latin-1"))


async def mode_full() -> None:
    today = date.today()
    monday = today - timedelta(days=today.weekday())

    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(
        cookie_jar=jar, timeout=aiohttp.ClientTimeout(total=60),
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"},
    ) as session:
        mondays = [monday, monday + timedelta(weeks=1)]
        payload_by_week: dict[date, str] = {}
        for wk in mondays:
            # full sub-chain per week (planning connect → getDatas),
            # like the browser on every period change
            rp = _mod.KelioReplay(session)
            await rp.login()
            await rp.connect_portail()
            await rp.connect_planif()
            sid, uuid = rp.session_id, rp.rpc_uuid
            referer = rp.planif_referer
            await rp.chain(wk)
            payload_by_week[wk] = await asyncio.to_thread(_read_getdatas)
            await asyncio.to_thread(_write_week_sample, wk, payload_by_week[wk])

            # --- name → resource id probes (1 id per call) ---
            if wk == monday:
                print("\n=== resource id -> employee mapping (1 id per call) ===")
                for rid in RESOURCE_IDS:
                    p = (
                        '8,"com.bodet.bwt.core.type.communication.BWPRequest","java.util.List",'
                        '"java.lang.Integer","[I","java.lang.String","<UUID>","getValueForListeSalaries",'
                        '"com.bodet.bwt.gtp.serveur.service.planif.ListSalarieBWTService",'
                        f"0,1,2,2,-21,3,1,{rid},2,{sid},4,5,4,6,4,7"
                    ).replace("<UUID>", uuid)
                    dec = await dispatch_raw(session, p, sid, referer)
                    strings = re.findall(r'"([^"]+)"', dec)
                    skip = {"BWPResponse", "NULL", "ValeurPersoBWT", "[[I", "[I",
                            "[[Ljava.lang.String;", "[Ljava.lang.String;", "java.lang.String"}
                    names = [s for s in strings if s not in skip
                             and not re.fullmatch(r"[\d/]+", s)
                             and not s.endswith(("BWT", "String;"))]
                    print(f"  {rid} -> {names}")

        print()
        for wk in mondays:
            rows = parse_rows(payload_by_week[wk], RESOURCE_IDS, wk)
            print(f"=== agendas per row (week {wk:%d/%m/%Y}) ===")
            for rid, agenda in rows.items():
                slots = " | ".join(
                    f"{a['date']}: {','.join(s['start'] + '-' + s['end'] for s in a['timeSlots']) or 'repos'}"
                    for a in agenda)
                print(f"  {rid}: {slots}")
            print()


def parse_rows(payload: str, resource_ids: list[int], monday: date) -> dict[int, list[dict]]:
    """Raw parse: for each resource id, the time slots per day.

    Structure validated on the sample: 56 cells (8 rows × 7 days),
    each cell starts with 5,6,1 and contains items whose string array
    (11,<n>,12,<ref>...) carries the « HH:MM/HH:MM » slots.
    """
    tokens: list[tuple[str, object]] = []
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
                tokens.append(("N", int(tok)))
            i = j
    count = int(tokens[0][1])  # type: ignore[arg-type]
    hdr = [v for ty, v in tokens[1:1 + count]]  # type: ignore[misc]
    vals = [v for _, v in tokens[1 + count:]]  # type: ignore[misc]

    def slot_str(v: object) -> str | None:
        if isinstance(v, str) and re.fullmatch(r"\d{1,2}:\d{2}/\d{1,2}:\d{2}", v):
            return v
        if isinstance(v, int) and 0 <= v < len(hdr) and re.fullmatch(
                r"\d{1,2}:\d{2}/\d{1,2}:\d{2}", hdr[v] or ""):
            return hdr[v]
        return None

    starts = [k for k in range(len(vals) - 2)
              if vals[k] == 5 and vals[k + 1] == 6 and vals[k + 2] == 1]
    rows: dict[int, list[dict]] = {}
    n_days = 7
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(vals)
        slots = []
        for k in range(start, end - 1):
            if vals[k] == 12:  # type java.lang.String
                s = slot_str(vals[k + 1])
                if s:
                    slots.append(s)
        rid = resource_ids[idx // n_days] if idx // n_days < len(resource_ids) else None
        day = idx % n_days
        the_date = (monday + timedelta(days=day)).strftime("%d/%m/%Y")
        entry = {"date": the_date, "timeSlots": []}
        for s in slots:
            a, b = s.split("/")
            entry["timeSlots"].append({"start": a, "end": b})
        rows.setdefault(rid, []).append(entry)
    return rows


async def mode_probe() -> None:
    """Remaining client uncertainties: list of ids (getIdSalaries) and empty getDatas."""
    today = date.today()
    monday = today - timedelta(days=today.weekday())

    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(
        cookie_jar=jar, timeout=aiohttp.ClientTimeout(total=60),
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"},
    ) as session:
        rp = _mod.KelioReplay(session)
        await rp.login()
        await rp.connect_portail()
        await rp.connect_planif()
        sid, uuid = rp.session_id, rp.rpc_uuid
        referer = rp.planif_referer
        await rp.chain(monday)

        async def send(payload: str, label: str) -> str:
            now_ms = int(time.time() * 1000)
            body = bwp_encode(payload).encode("utf-8")
            headers = {
                "Accept": "*/*", "Cache-Control": "no-cache",
                "Content-Type": "text/bwp;charset=UTF-8",
                "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT",
                "X-Requested-With": "XMLHttpRequest", "Origin": BASE,
                "X-KELIO-STAT": f"cst={now_ms}", "Referer": referer,
            }
            async with session.post(f"{DISPATCH}?{now_ms}", data=body, headers=headers) as r:
                raw = await r.read()
                print(f"[{label}] HTTP {r.status}")
                if r.status != 200:
                    return ""
                return bwp_decode(raw.decode("utf-8"))

        # 1. getIdSalaries: does the response give the ids of the grid?
        # (payload identical to validerOuverturePlanning but with the getIdSalaries method)
        d = lambda x: x.strftime("%Y%m%d")
        sunday = monday + timedelta(days=6)
        year = monday.year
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
            f"{d(monday)},5,13,10,{d(sunday)},8,-32768,8,1,8,{sid},14,15,14,16,14,17"
        ).replace("<UUID>", uuid)
        dec = await send(getids, "getIdSalaries")
        print("getIdSalaries :", dec[:400])
        m = re.search(r"3,(\d+),((?:\d+,)+\d+)", dec)
        if m:
            print("detected ids:", m.group(2))

        # 2. getDatas with an empty id list
        getdatas_empty = (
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
            f",4,{sid},14,15,14,16,14,17"
        ).replace("<UUID>", uuid)
        dec2 = await send(getdatas_empty, "getDatas(ids vides)")
        print("getDatas vide, len:", len(dec2))
        if dec2:
            print("start:", dec2[:200])


async def mode_client() -> None:
    """Validates the custom_components/kelio/kelio_rpc.py module against the real server."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if root not in sys.path:
        sys.path.insert(0, root)
    from custom_components.kelio import kelio_rpc as kr

    today = date.today()
    monday = today - timedelta(days=today.weekday())
    name = os.environ.get("KELIO_SALARIE")
    if not name:
        raise SystemExit("Set KELIO_SALARIE (tracked employee name)")
    async with kr.KelioRpcClient(f"{BASE}/open/login",
                                 os.environ["KELIO_USER"], os.environ["KELIO_PASS"]) as client:
        agendas = await client.fetch_agendas([monday, monday + timedelta(weeks=1)], name)
        for wk, agenda in agendas.items():
            print(f"=== {name} — week {wk:%d/%m/%Y} ===")
            for day in agenda:
                slots = ",".join(f"{s['start']}-{s['end']}" for s in day["timeSlots"]) or "repos"
                mentions = ",".join(day.get("mentions", [])) or "-"
                icons = ",".join(day.get("icons", [])) or "-"
                patterns = ",".join(day.get("patterns", [])) or "-"
                print(f"  {day['date']}: {slots} | mentions: {mentions} | "
                      f"icons: {icons} | patterns: {patterns}")


def mode_samples() -> None:
    """Validate the production parser on the raw samples saved by ``full``."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if root not in sys.path:
        sys.path.insert(0, root)
    from custom_components.kelio import kelio_rpc as kr

    paths = sorted(
        os.path.join(_mod.OUT, name) for name in os.listdir(_mod.OUT)
        if name.startswith("07_getDatas_decoded_") and name.endswith(".txt")
    )
    if not paths:
        raise SystemExit("No weekly samples found; run the full mode first")
    for path in paths:
        week = date.fromisoformat(os.path.basename(path).removesuffix(".txt").rsplit("_", 1)[-1])
        with open(path, encoding="utf-8") as fh:
            payload = fh.read()
        print(f"=== samples {week:%d/%m/%Y} ===")
        for row, agenda in kr.parse_cells(payload, week).items():
            for day in agenda:
                if not day["mentions"] and not day["icons"]:
                    continue
                mentions = ",".join(day["mentions"]) or "-"
                icons = ",".join(day["icons"]) or "-"
                patterns = ",".join(day["patterns"]) or "-"
                print(f"  row {row} {day['date']}: mentions={mentions} | "
                      f"icons={icons} | patterns={patterns}")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "full"
    if mode == "full":
        asyncio.run(mode_full())
    elif mode == "probe":
        asyncio.run(mode_probe())
    elif mode == "client":
        asyncio.run(mode_client())
    elif mode == "samples":
        mode_samples()
    else:
        raise SystemExit(f"mode inconnu : {mode}")
