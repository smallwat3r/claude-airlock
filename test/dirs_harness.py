"""What the checks of the directories mounted next to the project share: the
settings that name them."""

from __future__ import annotations

import os

from harness import FOLDS_CASE

from claude_airlock import settings


def planned_settings(env: dict[str, str] | None = None) -> settings.Settings:
    """The settings of a launch a check plans itself through
    cli.session_run_args, from env: let go ahead where the temporary
    directories fold case, as the launches of the harness are (see
    FOLDS_CASE of harness.py), for the project's .env not to refuse it,
    and without the dashboard, as they are too: a session run in-process
    would start it in the background, its docker run racing the check."""
    defaults = {**FOLDS_CASE, "CLAUDE_AIRLOCK_DASHBOARD": "0"}
    return settings.load_settings({**defaults, **(env or {})}, os.devnull)
