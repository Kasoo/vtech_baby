"""Constants for the vtech_baby integration."""
from __future__ import annotations

DOMAIN = "vtech_baby"

# Config-entry data
CONF_UID = "uid"
CONF_ACCOUNT = "account"
CONF_AV_PASSWORD = "av_password"
CONF_AUTHKEY = "authkey"
CONF_MAC = "mac"
CONF_PLAIN = "plain"               # a version-1 (plain-mode) camera; entries from before it lack the key: False
CONF_QR = "qr"                     # form field only; the QR text itself is never stored

# Version 1 entries ran on the vendor's SDK: the entry named its directory, and the HA config directory
# held the libraries extracted from the user's upload and their patched copies. The migration to
# version 2 removes all three.
CONF_SDK_DIR = "sdk_dir"
SDK_DIRS = (("vtech_baby", "sdk"), ("vtech_baby", "lib"))

# Session tuning. 20 s keepalive is the interval tested over an idle hour.
KEEPALIVE_S = 20.0
RECONNECT_MIN_S = 10.0
RECONNECT_MAX_S = 300.0
# Pairing mode lasts about three minutes (kit 07 §2): retry often while it lasts, and ask for new
# credentials only if it outlasts this.
PAIRING_MODE_RETRY_S = 15.0
PAIRING_MODE_GRACE_S = 300.0

# The README section on enhanced security and how to undo it, for the recovery text.
RECOVERY_URL = "https://github.com/Kasoo/vtech_baby/blob/main/RECOVERY.md"
# The user guides the pairing errors link to, and where to report a camera.
CREDENTIALS_URL = "https://github.com/Kasoo/vtech_baby/blob/main/CREDENTIALS.md"
COMPATIBILITY_URL = "https://github.com/Kasoo/vtech_baby/blob/main/COMPATIBILITY.md"
ISSUES_URL = "https://github.com/Kasoo/vtech_baby/issues/new"

# DEVINFO models reported to work: setup warns about any other (config_flow, step "untested_model").
# The 7" kits' cameras may report the 5" model of the same camera form, so RM7754 and RM7764 may never
# appear; they are listed because their parent units run the same firmware as the 5" ones.
TESTED_MODELS = frozenset({"RM5754", "RM5764", "RM7754", "RM7764"})

# DEVINFO models the enhanced-security switch has been tried on live. Any other camera is asked whether it
# has run in enhanced mode before, because a failed switch locks the camera out.
ENHANCED_TESTED_MODELS = frozenset({"RM5754"})

# Prefixes of the DEVINFO models that pan and tilt, for firmware whose DEVINFO doesn't say (DevInfo.pan_tilt
# is None). RM5764 is confirmed on a camera, RM5766 not yet. The camera acks neither a movement nor an unsupported opcode, so support can't be probed: on
# any other such camera the movement buttons are created disabled.
MOVEMENT_MODEL_PREFIXES = ("RM5764", "RM5766")
MOVE_STEP_S = 0.5                       # how long one button press moves the camera

# Repair issue ids
ISSUE_RESTART_REQUIRED = "restart_required"   # a new module is installed; the loaded one runs until a restart
ISSUE_WORKER_CRASHED = "worker_crashed"       # no longer raised; deleted at setup
# Per entry (.format(entry_id)): the offer of enhanced security, a switch that ended locked out or without an
# answer, and a handset that hasn't reconnected since.
ISSUE_ENHANCED_AVAILABLE = "enhanced_available_{}"
ISSUE_ENHANCED_FAILED = "enhanced_failed_{}"
ISSUE_PARENT_NOT_BACK = "parent_not_reconnected_{}"

# Enhanced security (kit 09). The oldest parent handset build known to keep working through the switch.
MIN_PARENT_FW = "4.2.1.2"
ENHANCED_VERIFY_S = 90.0        # how long to wait for the camera to take an enhanced connect after the switch
ENHANCED_RETRY_S = 5.0          # between verify attempts
PARENT_RECONNECT_S = 300.0      # how long the handset has to connect again after the switch
PARENT_CHECK_S = 15.0           # between checks for it
WIFI_POLL_S = 600.0             # between Wi-Fi status reads (nothing pushes it)

SIGNAL_EVENT = "vtech_baby_event_{}"   # .format(entry_id); payload: (ops.EventReport, self_triggered)

# Notification-interval index -> seconds; index 0 ("default") is unmeasured, 6 = never.
NOTIFY_INTERVAL_S = {1: 60.0, 2: 180.0, 3: 300.0, 4: 600.0, 5: 1800.0}
SELF_TRIGGER_S = 10.0                  # sound events this long after a lullaby or talk-back are self-triggered
# The parent handset caps the camera to 720p and lifts the cap within seconds, live, but resolution
# isn't pushed (kit 40): re-read it this long after each parent-unit change (cumulative waits).
QUALITY_REREAD_S = (3.0, 7.0)
UNREAD_REREAD_S = (30.0, 60.0, 120.0)   # when to GET again what a full read timed out on
AUTH_UNANSWERED_TRIES = 3               # unanswered password checks in a row before re-authentication
