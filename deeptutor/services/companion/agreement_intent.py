"""从用户的完整指令提取一次跳过的范围。"""

import re
from typing import Literal

# M2 只处理明确限定当天的单次跳过。其他约定管理由后续工具处理。
_SKIP_TODAY = re.compile(
    r"(?:今晚|今天|今晚上)(?:这道题|的题)?(?:就|先)?(?:算了|不做(?:题)?了|跳过(?:这道题|一题)?|不用出题了)"
    r"|skip (?:today[’']s|tonight[’']s) question",
    re.IGNORECASE,
)


def skip_intent(text: str) -> Literal["once", "question"] | None:
    if not _SKIP_TODAY.fullmatch(text.strip().rstrip("。.!！")):
        return None
    return "question" if "题" in text or "question" in text.casefold() else "once"


def matches_skip(intent: str, content: str) -> bool:
    if intent == "once":
        return True
    return intent == "question" and bool(
        re.search(r"(?:出题|做题|练习题|习题|道[^，。！？]{0,16}题|\bquestions?\b)", content, re.I)
    )
