"""Constants for the HomeKit multi-service accessory."""

from typing import Final

DOMAIN: Final = "homekit_multi_service"

# Options of a config entry
CONF_PRIMARY: Final = "primary"
CONF_SECONDARY: Final = "secondary"
CONF_LABELS: Final = "labels"

# Data of a config entry: the slot of every entity that was ever a secondary one.
CONF_SLOTS: Final = "slots"

DEFAULT_PORT: Final = 21080

# Aid 1 is the bridge. Apple Home identifies the accessory and its services by these
# numbers, so changing any of them breaks what is already paired.
ACCESSORY_AID: Final = 2
PRIMARY_IID: Final = 20
SECONDARY_IID: Final = 100
IIDS_PER_SLOT: Final = 20

# How long Apple Home may show a requested value that Home Assistant has not reported.
CONFIRM_SECONDS: Final = 5

LISTEN_ADDRESSES: Final = ["0.0.0.0", "::"]
