"""Keep keys out of text that is about to become public.

People paste what they have on screen, and a skill folder can hold a key its
author forgot about. This finds the common shapes; it cannot find every secret.
"""

from __future__ import annotations

import re

# A real key has a digit; `sk-your-key-goes-here` and `skill-creator` are not keys.
_KEY = re.compile(
    r"\b(?:sk|pk|rk|xai|gsk|tvly|hf|gh[opusr]|github_pat|glpat|xox[abprs])[-_]"
    r"(?=[-_A-Za-z]*\d)[-_A-Za-z0-9]{16,}"
    r"|\b(?:AKIA|ASIA|AIza)(?=[-_A-Za-z]*\d)[-_A-Za-z0-9]{16,}"
    r"|(?<=Bearer )(?=[-._A-Za-z]*\d)[-._A-Za-z0-9]{16,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)


def remove_keys(text: str) -> str:
    return _KEY.sub("[removed key]", text)


def lines_with_keys(text: str) -> list[int]:
    """The 1-based lines on which a key starts."""
    return sorted({text.count("\n", 0, match.start()) + 1 for match in _KEY.finditer(text)})


__all__ = ["lines_with_keys", "remove_keys"]
