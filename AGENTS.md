# AGENTS.md — Kelio Home Assistant Integration

## Project context

Home Assistant custom integration that monitors an employee's Kelio schedule
(manager Planification view, current + next week), detects agenda changes and
notifies through a Home Assistant notify service.

**Structuring constraint**: no browser (nor Node) in the HA container.
The dialog with Kelio goes through a native HTTP RPC client (`kelio_rpc.py`)
that replays the GWT-RPC calls of the Bodet BWP web client (`text/bwp`
payloads, see `docs/kelio-rpc/FINDINGS.md`). Never launch a browser, local or
remote.

## Architecture

- `custom_components/kelio/const.py` — config keys, RPC timeouts.
- `kelio_rpc.py` — Kelio RPC client: login form → session UUID (issued in
  portail.jsp) → connect portail/planif → per week validerOuverturePlanning,
  setPlanning, setIdPersoSalarie, getIdSalaries, getDatas → parsing of the
  positional GWT-RPC stream into agendas `{date, timeSlots}`.
- `agenda_report.py` — agenda diff + change reports (English and French).
- `coordinator.py` — orchestration of a full cycle + Store (previous agendas);
  change detection compares the extracted agenda with the previous one.
- `config_flow.py` — initial config (Kelio + tracked employee) and options
  (scan frequency, weeks, notify service, report language).
- `sensor.py` / `binary_sensor.py` — entities (agendas, updates, timestamp).

## Rules

- The RPC protocol is documented in `docs/kelio-rpc/FINDINGS.md` (replayed by
  `docs/kelio-rpc/kelio-replay.py`). Keep the validated payloads and
  sequences unless there is a proven bug; any new discovery goes into
  FINDINGS.md.
- The tracked employee is resolved **by name** through
  `ListSalarieBWTService.getValueForListeSalaries` (1 id per call): grid ids
  are NOT employee ids and the batch response is not aligned.
- The RPC session UUID is issued by the server in the HTML of portail.jsp
  after login: never an arbitrary UUID (401 on all the following RPCs).
- Previous agendas are stored through the HA `Store`. No `/config/www`.
- No blocking disk write inside a coroutine: go through
  `hass.async_add_executor_job`.
- Kelio credentials only live in `entry.data` / `entry.options`.
- User-facing texts (config flow, options, entity names) are translated
  through HA translations: `strings.json` holds the English default,
  `translations/fr.json` the French version. Change-report notifications
  support both languages via the `language` option (`en` / `fr`).
- Tests: `pytest -q` must stay green; `ruff check` without errors. Tests must
  not touch the network nor launch a browser (aiohttp mocks).
- Verification against the real Kelio server (RPC replay): write/reuse a
  versioned Python test file (e.g. `docs/kelio-rpc/kelio-verify.py`) run via
  `python <file>` rather than one-liners/here-docs on the command line. Every
  ad hoc shell command requires manual user validation — do not create one
  for a reusable scenario: extend the existing verification file and run it
  again.

## Releases

When asked for help preparing a release, give me **10 possible release titles**,
with a description of the changes brought by the release. Write everything in
**English**, use a **joyful tone**, and add **emojis** 🎉🚀✨.

## Commands

```bash
pytest -q
ruff check custom_components tests
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe docs/kelio-rpc/kelio-verify.py client
docker compose -f docker-compose.dev.yml up -d homeassistant
```
