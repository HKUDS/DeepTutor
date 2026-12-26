"""Send test messages through the WeChat Official Account test account.

Fill in ``data/user/workspace/coco/wechat_mp.json`` first (see
deeptutor/coco/wechat_mp.py), then from the DeepTutor-CoCo root, in the
deeptutor conda env::

    python -X utf8 coco/tools/test_wechat_mp.py

Every follower listed in ``openids`` should receive a one-line test message
within seconds, plus a sample evening summary when ``daily_template_id`` is
filled in.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS = REPO_ROOT / "data" / "user" / "workspace" / "coco" / "wechat_mp.json"
MESSAGE = "【CoCo 测试】这是一条测试消息，收到就说明能推送到这里了。"
SAMPLE_DAY = (
    ("who", "coco 测试样例"),
    ("homework", "Q12复杂逻辑推理 完成 10 题，对 8 题"),
    ("video", "1 集：「第1集」看完"),
    ("practice", "做了 10 题，对 8 题，错 2 题"),
    ("wrong", "长方形周长 92 厘米……；甲乙丙三袋苹果……"),
    ("ask", "5 次"),
    ("points", "现在 35 分"),
)


def main() -> int:
    os.environ.setdefault("DEEPTUTOR_HOME", str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT))
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    from deeptutor.coco.wechat_mp import load_mp_settings, send_mp

    settings = load_mp_settings(SETTINGS)
    if settings is None:
        print(f"还没填好：{SETTINGS}\n需要 appid、appsecret、template_id 和至少一个 openid。")
        return 1
    if not asyncio.run(send_mp(settings, MESSAGE)):
        print("发送失败，原因见上面的提示。")
        return 1
    print("「内容」模板：已发送（失败的关注者会在上面列出）。")
    if not settings.daily_template_id:
        print("没填 daily_template_id：每晚总结会挤成一行发到「内容」模板。")
        return 0
    if not asyncio.run(send_mp(settings, "", SAMPLE_DAY)):
        print("每晚总结模板发送失败，原因见上面的提示。")
        return 1
    print("每晚总结模板：已发送一条样例。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
