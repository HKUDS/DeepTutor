"""Admission checks shared by discovery and every local inference call."""

import os


def local_agents_enabled() -> bool:
    # Desktop sets this only for its private loopback backend. Source servers
    # must opt in explicitly. Never infer trust from a browser URL alone.
    if os.getenv("DEEPTUTOR_LOCAL_AGENTS") != "1" or os.getenv("DEEPTUTOR_LOOPBACK_SERVER") != "1":
        return False

    from deeptutor.multi_user.context import get_current_user
    from deeptutor.multi_user.models import LOCAL_ADMIN_ID
    from deeptutor.services.auth import AUTH_ENABLED
    from deeptutor.services.llm.utils import running_in_container

    user = get_current_user()
    return (
        not AUTH_ENABLED
        and not running_in_container()
        and not os.getenv("KUBERNETES_SERVICE_HOST")
        and user.is_admin
        and user.id == LOCAL_ADMIN_ID
    )
