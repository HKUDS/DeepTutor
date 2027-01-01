"""Base environment shared by plugin installers and workers."""

import os

_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    # SYSTEMROOT without SYSTEMDRIVE makes a Python installed from the
    # Microsoft Store drop a "%SystemDrive%" folder into the working directory.
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "PATHEXT",
)


def plugin_environment() -> dict[str, str]:
    return {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
