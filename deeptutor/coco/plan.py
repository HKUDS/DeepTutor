"""The tutor's hidden solution plan.

For every new problem the tutor persona opens its reply with a ```coco-plan
block: the answer, the shortest grade-4 path and the hint order. Writing it
first makes the model finish the problem before its first hint, and keeping
it in the transcript keeps later turns on the same path. The child must never
see it, so every place that hands a reply to the child, or to a model that
writes for the child (Tab completion), strips it first. The web client has the
same rule in ``web/components/coco/plan/plan.ts``.
"""

from __future__ import annotations

import re

FENCE_OPEN = "```coco-plan"
# A closed block, or an unfinished one at the end of a streaming reply.
_PLAN_RE = re.compile(
    r"^[ \t]*```coco-plan[^\n]*\n(?:.*?^[ \t]*```[ \t]*(?:\n|\Z)|.*\Z)", re.S | re.M
)


def strip_plan(text: str) -> str:
    """``text`` without its ```coco-plan blocks."""
    if FENCE_OPEN not in text:
        return text
    return _PLAN_RE.sub("", text).strip()
