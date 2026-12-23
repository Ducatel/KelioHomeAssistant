"""Constants for the Kelio integration (native Bodet BWP RPC client)."""

from typing import Final

DOMAIN: Final = "kelio"
MANUFACTURER: Final = "Ducatel"

# --- Kelio connection ---
CONF_KELIO_URL: Final = "kelio_url"
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"
# Data key kept as "salarie_name" for backward compatibility with existing entries
CONF_EMPLOYEE_NAME: Final = "salarie_name"
DEFAULT_EMPLOYEE_NAME: Final = ""

# --- Native RPC client (Bodet BWP) ---
RPC_TIMEOUT_S: Final = 60

# --- Options ---
CONF_SCAN_HOURS: Final = "scan_hours"
CONF_WEEKS_AHEAD: Final = "weeks_ahead"

DEFAULT_KELIO_URL: Final = "https://xxxxxx.kelio.io/open/login"
DEFAULT_SCAN_HOURS: Final = 24
DEFAULT_WEEKS_AHEAD: Final = 2

# --- Storage ---
STORAGE_VERSION: Final = 1
STORE_KEY_AGENDA: Final = "agenda"  # weekly agendas, keyed by the Monday's ISO date

# Week labels — storage keys, do not rename: previously stored agendas use them
WEEK_CURRENT: Final = "semaineCourante"
WEEK_NEXT: Final = "semaineSuivante"

PLATFORMS: Final = ["binary_sensor", "sensor", "button"]
