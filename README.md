# Kelio — Home Assistant Integration 🎉

[![Validate](https://github.com/Ducatel/KelioHomeAssistant/actions/workflows/validate.yml/badge.svg)](https://github.com/Ducatel/KelioHomeAssistant/actions/workflows/validate.yml)
[![codecov](https://codecov.io/gh/Ducatel/KelioHomeAssistant/graph/badge.svg)](https://codecov.io/gh/Ducatel/KelioHomeAssistant)
[![Release](https://img.shields.io/github/v/release/Ducatel/KelioHomeAssistant)](https://github.com/Ducatel/KelioHomeAssistant/releases)
[![License](https://img.shields.io/github/license/Ducatel/KelioHomeAssistant)](LICENSE)
![Installations](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=installations&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=%24.kelio.total)

Happy news for your work week! This custom Home Assistant integration keeps an eye on
the **Kelio planning** (manager's Planification view) of one employee, spots every
change in the current and upcoming weeks, and hands the raw diff to your Home
Assistant automations — notifications included.

## How it works ✨

The integration talks to Kelio in **plain native HTTP**: it replays the GWT-RPC calls
(`text/bwp`) made by the Bodet BWP web client — crisp, deterministic API calls. The
only dependency is aiohttp, which Home Assistant already ships. 🚀

```
Home Assistant (KelioRpcClient) ──HTTP──► Kelio (bwpDispatchServlet)
        │
        ├─ login form → RPC session UUID (issued in portail.jsp)
        ├─ connect portail + connect planif → SID
        ├─ per week: validerOuverturePlanning, setPlanning,
        │  setIdPersoSalarie, getIdSalaries, getDatas
        └─ positional GWT-RPC stream parsing → agenda {date, timeSlots, mentions, icons, patterns}
```

On every cycle (default: once a day):

1. Log in to Kelio → open the planning session
2. For each tracked week: load the resource grid
3. Resolve the tracked employee **by name** (`getValueForListeSalaries`)
4. Extract time slots, mentions, image names and raw patterns from their row
5. Diff against the previously stored agenda (Home Assistant Store) → the raw
   changes are published on the entities for your automations

The protocol is lovingly documented in [`docs/kelio-rpc/FINDINGS.md`](docs/kelio-rpc/FINDINGS.md),
and you can replay it outside Home Assistant with
`docs/kelio-rpc/kelio-replay.py` / `docs/kelio-rpc/kelio-verify.py`. 🔬

## Installation 📦

[![Add to Home assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Ducatel&repository=KelioHomeAssistant&category=integration)

- **HACS**: add this repository as a custom repository → category *Integration*.
- **Manual**: copy `custom_components/kelio/` into `/config/custom_components/kelio/`
  and restart Home Assistant.

### Configure 🛠️

Settings → Devices & services → Add → **Kelio**:

| Field | Example |
|---|---|
| Kelio URL | `https://xxxxxx.kelio.io/open/login` |
| Username / password | manager account (with Planification view access) |
| Tracked employee | `DUPONT` (name, case-insensitive) |

The **options** (pencil icon on the entry) let you tweak the tracked employee
name, scan frequency (hours, default 24) and the number of weeks to watch (1 to 4).

Entries created with older versions of the integration are migrated automatically:
stale keys are purged. 🧹

## Entities 🌟

| Entity | Description |
|---|---|
| `binary_sensor.kelio_current_week_planning_updated` | current week's agenda changed during the last cycle |
| `binary_sensor.kelio_next_week_planning_updated` | same for next week |
| `sensor.kelio_current_week_agenda` | extracted agenda (attributes `agenda`, `agenda_json`) |
| `sensor.kelio_next_week_agenda` | same for next week |
| `sensor.kelio_last_update` | timestamp of the last successful cycle |

Entity display names are translated: English is the default (`strings.json`) and a
French version is provided (`translations/fr.json`).

### Change detection & entity behaviour 🔍

Worth knowing exactly *when* things move, so your automations behave:

- **Change detection happens during the scan itself.** On every cycle the freshly
  fetched agenda of each week is diffed against the previous one kept in the
  Home Assistant Store (`.storage/kelio_<entry_id>.json`, one file per entry).
  The very first cycle only builds that baseline and triggers nothing.
- **The `*_planning_updated` binary sensors are latched, not pulses.** When a scan
  finds changes for its week, the binary sensor switches to *Detected* and **stays
  on until the next scan**. A quiet
  scan turns it back to *Clear*.
  → Trigger your automations on the `off → on` transition, not on "is on".
- **`sensor.kelio_last_update` is the timestamp of the last *successful* cycle**,
  whether or not it found changes. If a scan fails (Kelio unreachable, RPC error),
  the previous data is kept, so the timestamp conveniently freezes on the last
  check that actually worked — a nice way to notice the integration stopped
  refreshing. It is a device-class `timestamp` sensor, so HA shows an absolute
  date/time; for a friendly "2 hours ago", use a template:
  `{{ relative_time(states.sensor.kelio_last_update) }}`.

The `agenda` attribute is a list of days, each with its time slots and raw
Kelio metadata:

```yaml
- date: "07/12/2026"
  timeSlots:
    - { start: "11:00", end: "13:00" }
    - { start: "14:00", end: "19:00" }
  mentions: []
  icons: []
  patterns: ["AA==", "ICAg"]
```

`mentions` contains Kelio labels such as `RC`, `RPLV`, `RPS` or `RPD`;
`icons` contains image filenames; `patterns` contains the raw base64 `BTrame`
values. The planning label `ANIMA` is ignored, and business meanings are not
hard-coded. Feed it into templates, Markdown cards, or automations — the sky's
the limit! ☁️

### Notifications via automations 🔔

The integration does **not** send notifications itself: it publishes the change
detection, and Home Assistant decides what to do with it — a `notify` service, a
Telegram message, a TTS announcement, anything. This keeps the choice of channel,
recipients and message format entirely yours.

The raw diff of the last cycle lives in the `changes` attribute of each
`*_planning_updated` binary sensor — a list of `{date, before, after}` entries
(`before`/`after` are day agendas, `null` when the day was added or removed):

```yaml
- date: "08/12/2025"
  before:
    date: "08/12/2025"
    timeSlots: [{ start: "09:00", end: "13:00" }]
  after:
    date: "08/12/2025"
    timeSlots: [{ start: "08:00", end: "12:00" }]
```

A ready-to-adapt automation (trigger on the `off → on` transition, notify with the
formatted diff) ships in [`sample/automation-notify-changes.yaml`](sample/automation-notify-changes.yaml).

Basic markdown card example:
````yaml
type: markdown
title: >
  {% set monday = states('sensor.kelio_current_week_agenda') %}
  {% if monday in ['unknown', 'unavailable', 'none'] %}
  📅 Kelio planning (unavailable)
  {% else %}
  📅 Week of {{ monday }}
  {% endif %}
content: |
  {% set agenda = state_attr('sensor.kelio_current_week_agenda', 'agenda') or [] %}
  {% set note_names = {
    'CP': 'Congé payé',
    'ATT': 'Accident de travail',
    'ANIMA-OUV': 'Ouverture de l’animalerie',
    'ANIMA-FER': 'Fermeture de l’animalerie',
    'RC': 'Récupération',
    'RPLV': 'Repos planifié du lundi au vendredi',
    'RPS': 'Repos samedi',
    'RPD': 'Repos dimanche'
  } %}
  {% set days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'] %}
  {% set today = now().strftime('%d/%m/%Y') %}

  {% for day in agenda %}
  {% set d = strptime(day.date, '%d/%m/%Y') %}
  {% set slots = day.timeSlots %}
  {% set note_labels = namespace(labels=[]) %}
  {% for mention in day.get('mentions', []) or [] %}
  {% set note_labels.labels = note_labels.labels + [note_names.get(mention, mention)] %}
  {% endfor %}
  {% set hours = namespace(h=0) %}
  {% for s in slots %}
    {% set hours.h = hours.h + (strptime('2020 ' + s.end, '%Y %H:%M')
                  - strptime('2020 ' + s.start, '%Y %H:%M')).total_seconds() / 3600 %}
  {% endfor %}
  {% set label = days[d.weekday()] ~ ' ' ~ day.date[:-5] %}

  {% if day.date == today %}
  #### 📍 {{ label }} — today
  {% elif d.date() < now().date() %}
  ~~{{ label }}~~ *(past)*
  {% else %}
  **{{ label }}**
  {% endif %}

  {% if slots | length == 0 %}
  😴 Rest
  {% else %}
  🕐 {% for s in slots %}**{{ s.start }} – {{ s.end }}**{% if not loop.last %}  ·  {% endif %}{% endfor %}  ⟶  **{{ hours.h | round(0, 'floor') }} h**
  {% endif %}

  {% if note_labels.labels | length > 0 %}
  📝 {{ note_labels.labels | join(' · ') }}
  {% endif %}

  ---

  {% endfor %}
````

The card translates `CP`, `ATT`, `RC`, `RPLV`, `RPS`, `RPD`, `ANIMA-OUV` and
`ANIMA-FER` using the labels above; any other mention is displayed unchanged.

## Development 💻

```bash
pip install -r requirements_test.txt
pytest -q
# with code coverage:
pytest --cov=custom_components/kelio --cov-report=term-missing
ruff check custom_components tests
# end-to-end check against the real server (outside HA):
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe docs/kelio-rpc/kelio-verify.py client
```

#### Test coverage

Measured on `custom_components/kelio/` only (`tests/`, `docs/` and
`translations/` are excluded, see `.codecov.yml`), uploaded to Codecov by the
`Validate` workflow on every push/PR — badge in the header of this README.

- **kelio_rpc:** `text/bwp` encode/decode round-trip, GWT-RPC stream parsing
  (grid ids, cells, employee ids, session UUID), end-to-end `fetch_agendas`
  with a faked aiohttp session (login, per-week cycle, HTTP 401, unknown name).
- **agenda_report:** first-run baseline, no-change, modified, added/removed days.
- **coordinator:** per-entry storage files, storage keying by Monday's ISO date,
  weekly-rollover regression, pruning of stale/legacy store entries, and auth
  failure handling.
- **config_flow:** https URL validation and normalization, safe form fields,
  login validation, and reauthentication.

A local Home Assistant instance is available for manual testing via
`docker-compose.yml` — it mounts `custom_components/kelio/` into the container:

```bash
docker compose -f docker-compose.yml up -d homeassistant
# then open http://localhost:8123
```

Tests never touch the network — RPC traffic is mocked. ✅

## Known limitations 🙏

- The tracked employee is resolved by name in the current week's grid: if the name
  changes (marriage!) or disappears from the population, update the option.
- The Kelio push channel (`/open/push/*`) is not used: changes are detected on the next
  cycle (default: once a day).

## Proudly built with Mistral AI Vibe 🧡

This project was **proudly developed with the help of
[Mistral AI Vibe](https://mistral.ai)** — from cracking the GWT-RPC wire format to
shipping the final integration, the coding agent did the heavy lifting while the human
steered the ship.

If you enjoy this project and would like to **sponsor its journey**, the author would
be absolutely delighted! Your support keeps the commits coming and the adventures
going. 💛
