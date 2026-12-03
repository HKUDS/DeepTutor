"""Extra rules for the composer's Tab-completion on a learner account.

DeepTutor predicts the line the user will type next. A ten-year-old types
slowly, so that help is welcome, but the upstream rules are written for
adults: after "这题从哪个点出发？" it offered "从B出发，最后停在C。" — the
answer itself, one Tab away. On a learner account the completion may finish
her own question or say what she does not understand, never the answer or
the next step.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

LEARNER_RULES_ZH = """

## 额外规矩：这是小学四年级孩子的学习账号（优先于上面所有规则）
- 补全只帮她把**她自己想问的问题、想说的话**说完整，例如「我还是不懂第二步」「为什么要乘 4？」「能画个图给我看吗？」「这题我会了」。
- **绝不**写出题目的答案、数字结果、算式、填法、走法或结论（例如「从B出发，最后停在C」「是 11」「先算 28÷4」），也不写解题的下一步该怎么做。
- 老师刚问了她问题、或让她算 / 数 / 填时，只能写请求提示或说明哪里没懂的话，例如「能给我一点提示吗？」「我没看懂你问的是什么」。
- 拿不准时，写「能给我一点提示吗？」。"""

# The upstream budget (120) leaves no room for the task model's own thinking:
# the line comes back empty or cut off.
LEARNER_MAX_TOKENS = 1500


def is_learner() -> bool:
    try:
        from deeptutor.multi_user.learning_access import current_learning_policy

        return current_learning_policy() is not None
    except Exception:  # no request context (CLI, tests): treat as a normal user
        logger.debug("Learner check unavailable", exc_info=True)
        return False


def hint_system_prompt(base: str, learner: bool | None = None) -> str:
    """The upstream prompt, plus the learner rules on a learner account."""
    return base + LEARNER_RULES_ZH if (is_learner() if learner is None else learner) else base


def hint_max_tokens(base: int, learner: bool | None = None) -> int:
    return max(base, LEARNER_MAX_TOKENS) if (is_learner() if learner is None else learner) else base
