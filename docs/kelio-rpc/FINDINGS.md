# Kelio RPC protocol (Bodet BWP) — observations from 07/12/2026\r
\r
Instance: https://xxxxxx.kelio.io — GWT (Bodet BWT), everything goes through a single RPC endpoint.\r
\r
## Endpoints\r
- `POST /open/j_spring_security_check` — Spring form login (j_username/j_password) → session cookie.\r
- `POST /open/bwpDispatchServlet?<epoch_ms>` — THE single RPC endpoint, content-type `text/bwp`.\r
- `/open/push/listen?id=…`, `/open/push/subscribe/<id>/<Protocol>` — long-poll push channel (useless in pull mode).\r
\r
## "text/bwp" obfuscation (reversible, cracked)\r
The `dOg`/`cOg` encoder was found in `/open/bwt/planif/<hash>.cache.js`:\r
- header: `¤` + char(48+len(key)) + for i<len(key): char(48+key[i]+i%11) ; key = random, length 4..37, values 0..14\r
- payload: each char c at index j → c + key[j%len] - (j%17)\r
- Decoding: key[i]=ord(h[2+i])-48-(i%11) ; out[j]=chr(ord(p[j])-key[j%len]+(j%17))\r
- Encoding is optional on the client side (the first "connect" goes out in clear) → the server reads the key from the header.\r
See `bwp_decode()` / `bwp_encode()` in `custom_components/kelio/kelio_rpc.py`.\r
\r
## RPCs identified\r
Typical GWT-RPC format: `n,"com.bodet.bwt.core.type.communication.BWPRequest",<types…>,<service>,<method>,<params>`.\r
- **PlanifRessourceBWTService** (com.bodet.bwt.gtp.serveur.service.planif) — loads the grid.\r
  Param `ParamChargementBWT` (ParamPeriodeBWT + start/end BDate, TypePlanningBWT, ParamCelluleBWT…).\r
  Response `PlanningRessourceBWT`: CelluleGlobalBWT / ItemCelluleGlobalBWT — contains the schedules\r
  in clear text: "09:00/12:00","13:00/19:00", employee names, colors, patterns. (12 KB/week)\r
- **ListSalarieBWTService** — employee list + ids (the tracked employee: id 19177, etc.)\r
- Also supported: ContextPlanningBWTService, FiltreSalarieBWTService, OptionsPlanifBWTService,\r
  PaletteBWTService, Personnalisation*MenuContextuelBWTService, GlobalBWTService, PortailBWTService.\r
\r
## Verdict\r
Feasible in pure HTTP (aiohttp): form login → replay the ParamChargementBWT RPC with the desired dates\r
(BDate is serialized as a string "dd/mm/yyyy" — see the literal dates in the payloads). The schedule comes\r
back as structured text data. Remaining risk: the BWP serialization format is undocumented and\r
follows Kelio versions — correlate it with a regression test (text diff of the responses).\r
\r
## Using the scripts\r
Credentials are not in the scripts: pass them via the environment\r
(`KELIO_USER`, `KELIO_PASS`), the URL via `KELIO_BASE`, the tracked employee via `KELIO_SALARIE`.\r
\r
## Session of 08/12 — full chain validated in pure HTTP (kelio-replay.py)\r
\r
Minimal chain:\r
\r
1. `GET /open/login` — the page answers HTTP 401 with the HTML (normal), extract `_csrf_bodet`.\r
2. `POST /open/j_spring_security_check` with **`ACTION=ACTION_VALIDER_LOGIN`** (NOT an empty value),\r
   `username`, `password`, `_csrf_bodet` → 302 to `/open/bwt/portail.jsp`.\r
3. **Extract the RPC session UUID from the portail.jsp HTML** (regex\r
   `[0-9a-f]{8}-[0-9a-f]{4}-...`). This is THE token expected in every dispatch:\r
   a random UUID → Tomcat HTTP 401 on all RPCs after the connects.\r
4. `PortailBWTService.connect` (clear, Long hi/lo timestamp) → 200.\r
5. `GlobalBWTService.connect(Short 20, Long)` (clear) → the response contains the planning\r
   session SID, regex `600000,\d+,(\d{2,6})` (global server counter).\r
6. `setIdPopulation` → `validerOuverturePlanning` → `setPlanning` →\r
   `setIdPersoSalarie` → `getDatas` (text/bwp encoded, any valid key works,\r
   e.g. [3,1,4,1,5]) → 200, response `PlanningRessourceBWT` with schedules in clear text.\r
\r
Other facts:\r
- Header `X-KELIO-STAT: cst=<epoch_ms>` sent by the GWT client on every dispatch;\r
  accepted without an `&old=` accumulator (the server does not require one).\r
- Push channel (`/open/push/connect` → id, `subscribe`, `listen`) **not required**.\r
- BWP responses are UTF-8; the portal connect also answers 200 without a valid UUID —\r
  only the subsequent RPCs are rejected.\r
- GWT `Long` values are serialized as two **signed** 32-bit integers. The low word
  must become negative when its high bit is set; an unsigned value makes the server
  return `ExceptionBWT` on `connect` (HTTP 200, without a planning SID).
- Replayed getDatas = 12110 chars, 10 time slots, identical to the browser sample.\r
\r
## Session of 27/12 — day mentions and visual metadata

A fresh `getDatas` capture for the weeks of 21/12/2026 and 28/12/2026 confirms
that the response string table contains more than time slots:

- Day/planning labels include `RC`, `RPLV`, `RPS`, `RPD`, `ATT`, `CP`,
  `ANIMA-OUV` and `ANIMA-FER`. Numeric strings such as `09192` are pattern ids,
  not mentions. `ANIMA` is the planning/population label and is not exposed as
  a day mention.
- Examples from the capture: `RC` is present on 29/12 for rows 2 and 3;
  `RPLV` is present on 25/12 for several rows; `RPS` and `RPD` identify the
  Saturday/Sunday rest cells. The RPC parser keeps these as raw codes.
- User-confirmed labels: `CP` = Congé payé, `ATT` = accident de travail,
  `RC` = récupération, `RPLV` = repos planifié du lundi au vendredi,
  `RPS` = repos samedi, `RPD` = repos dimanche, `ANIMA-OUV` = ouverture de
  l’animalerie and `ANIMA-FER` = fermeture de l’animalerie. These translations
  are used in the card examples; the RPC parser keeps the raw codes.
- `user_b.png` is an image filename associated with `ANIMA-OUV`/`ANIMA-FER`
  cells. It is exposed as `icons` without assuming that it is the crossed
  calendar icon.
- The `[B` marker (14) introduces base64-encoded `BTrame` byte arrays. The
  parser preserves them as `patterns`; their visual meaning still needs a
  separate protocol discovery.

Each parsed day now has `mentions`, `icons` and `patterns` in addition to
`timeSlots`. Agenda diffs detect mention/icon/pattern changes even when the time
slots are unchanged, while ignoring a pattern-only schema migration from legacy
stored agendas.

`kelio-verify.py full` saves each weekly response as
`/tmp/kelio_replay/07_getDatas_decoded_YYYY-MM-DD.txt`; the `samples` mode
parses those files offline. The verification script also accepts the local
`.env` aliases `LOGIN`/`PASSWORD` and `KELIO_URL`/`URL` without printing them.

## Artifacts\r
- kelio-replay.py: full replay, validated.\r
- kelio-verify.py: reusable verification (full / probe / client / samples modes).\r
