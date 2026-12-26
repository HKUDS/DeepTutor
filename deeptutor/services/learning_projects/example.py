"""An explicitly selected, network-free lab. Only reported outputs are checked."""

from __future__ import annotations

import re

from deeptutor.services.learning_projects.models import (
    Assignment,
    Check,
    Draft,
    LearningProject,
    ProgressSnapshot,
    Subject,
)


def attention_example(
    snapshot: ProgressSnapshot, prompt: str, current: LearningProject | None
) -> tuple[Draft, list[Check]]:
    zh = bool(re.search(r"[\u3400-\u9fff]", prompt))

    def tr(cn: str, en: str) -> str:
        return cn if zh else en

    def subject(cn: str, en: str, role: str, warmup: str) -> Subject:
        topic = next(
            (
                row
                for row in snapshot.topics
                if cn in row.name or en.casefold() in row.name.casefold()
            ),
            None,
        )
        start = warmup
        if topic and topic.total:
            if topic.assessed == topic.total:
                start = tr("已有考核记录，直接做迁移实验。", "Apply your assessed skills directly.")
            elif topic.gaps:
                start = tr("先复习", "Review first · ") + topic.gaps[0]
        return Subject(name=tr(cn, en), role=role, starting_point=start)

    english = subject(
        "英语",
        "English",
        tr("读懂英文算法说明", "Interpret an algorithm in English"),
        tr("圈出动作和先后顺序。", "Identify actions and their order."),
    )
    deep = subject(
        "深度学习",
        "Deep learning",
        tr("把相似度转换为权重", "Turn scores into weights"),
        tr("先用两个相同的分数观察权重。", "Start with two identical scores."),
    )
    math = subject(
        "高数",
        "Calculus",
        tr("检查梯度方向", "Check gradient signs"),
        tr("先写出商的求导法则。", "Start with the quotient rule."),
    )
    python = subject(
        "Python",
        "Python",
        tr("用可重复的输入检验实现", "Test with reproducible inputs"),
        tr("先写一个接收两个列表的函数。", "Start with a function taking two lists."),
    )
    steps: list[Assignment] = []
    checks: list[Check] = []

    def add(
        title: str,
        subjects: list[Subject],
        connection: str,
        task: str,
        criteria: str,
        question: str,
        correct: str,
        wrong: list[str],
    ) -> None:
        steps.append(
            Assignment(
                title=title,
                subjects=[s.name for s in subjects],
                connection=connection,
                task=task,
                criteria=criteria,
            )
        )
        checks.append(Check(question=question, correct=correct, distractors=wrong))

    add(
        tr("从英文还原计算顺序", "Extract the operations"),
        [english, deep],
        tr(
            "把英文动词转成注意力计算的两步伪代码。",
            "Turn two verbs into the first operations of attention.",
        ),
        "Scale the dot products by dividing them by the square root of the key dimension. "
        "Normalize the resulting scores with softmax. "
        + tr("依次写出两句的首个英文动词。", "Give the first verb in each sentence, in order."),
        tr("只交两个英文单词，用空格分开。", "Submit only two English verbs separated by a space."),
        tr("键的维度为 16，点积应除以多少？", "For key dimension 16, what is the divisor?"),
        "4",
        ["16", "8"],
    )
    add(
        tr("推导一个权重的梯度", "Differentiate one weight"),
        [math, deep],
        tr(
            "用偏导数判断一个分数改变时两个权重如何变化。",
            "Use partial derivatives to predict how the scores compete.",
        ),
        tr(
            "给定 p = exp(x)/(exp(x)+exp(y))，在 x=y=0 处求 p、∂p/∂x、∂p/∂y。",
            "For p = exp(x)/(exp(x)+exp(y)), compute p, ∂p/∂x and ∂p/∂y at x=y=0.",
        ),
        tr(
            "依次交三个小数，用空格分开。",
            "Submit three decimal values in order, separated by spaces.",
        ),
        tr("若 p=0.2，∂p/∂x 是多少？", "When p=0.2, what is ∂p/∂x?"),
        "0.16",
        ["0.2", "-0.16"],
    )
    add(
        tr("复现单头注意力", "Reproduce single-head attention"),
        [python, deep],
        tr(
            "把英文说明实现为 Python，核对权重和加权输出。",
            "Implement the specification in Python and check its weighted sum.",
        ),
        tr(
            "写一个 Python 函数。键维度为 4，点积为 [0, 2 ln(3)]，值为 [2, 6]。先缩放，再做 softmax，最后加权求和。",
            "Write a Python function for key dimension 4, dot products [0, 2 ln(3)] and values [2, 6]. Scale, apply softmax and take the weighted sum.",
        ),
        tr(
            "交两个权重和一个输出，保留两位小数，用空格分开。",
            "Submit both weights then the output, rounded to two decimals, separated by spaces.",
        ),
        tr(
            "只把值换成 [0, 8]，输出是多少？",
            "With only the values changed to [0, 8], what is the output?",
        ),
        "6",
        ["4", "8"],
    )
    add(
        tr("用极端输入检验数值稳定性", "Stress-test numerical stability"),
        [python, math, english, deep],
        tr(
            "把英文数值稳定性建议变成等价变换，用实验检验。",
            "Translate an English stability tip into an equivalent transformation and test it.",
        ),
        "Subtract the largest scaled score before exponentiation. "
        + tr(
            "用你的函数分别测试缩放后的分数 [0, 0]、[1000, 1000] 和 [1000, 1000+ln(3)]。值均为 [2, 6]。",
            "Run your function on scaled scores [0, 0], [1000, 1000] and [1000, 1000+ln(3)]. Values are [2, 6] throughout.",
        ),
        tr(
            "交三次加权输出，四舍五入到两位小数，用空格分开。",
            "Submit the three weighted sums, rounded to two decimals, separated by spaces.",
        ),
        tr(
            "给所有分数加同一个常数，精确计算的权重会怎样？",
            "In exact arithmetic, how does adding a constant to every score change the weights?",
        ),
        tr("保持不变", "Unchanged"),
        [tr("全部增大", "All increase"), tr("全部减小", "All decrease")],
    )
    start = current.completed if current else 0
    return Draft(
        title=tr("复现 Transformer 的缩放点积注意力", "Reproduce scaled dot-product attention"),
        outcome=tr(
            "用 Python 实现注意力，交付两组权重计算和数值稳定性测试结果。",
            "Implement attention in Python and report the weights and stability test outputs.",
        ),
        subjects=[english, deep, math, python],
        milestones=steps[start:],
    ), checks[start:]


def check_output(index: int, work: str, zh: bool) -> tuple[bool, str]:
    tokens = re.split(r"[\s,，]+", work.strip().casefold())
    if index == 0:
        passed = tokens == ["scale", "normalize"]
    else:
        expected = [(0.5, 0.25, -0.25), (0.25, 0.75, 5), (4, 4, 5)][index - 1]
        try:
            passed = len(tokens) == len(expected) and all(
                abs(float(value) - target) < 1e-6
                for value, target in zip(tokens, expected, strict=True)
            )
        except ValueError:
            passed = False
    if passed:
        return (
            True,
            "提交的结果和变式题均正确。"
            if zh
            else "Both the reported result and the new case passed.",
        )
    return False, (
        "变式题正确。请检查提交结果的数值、顺序和格式。"
        if zh
        else "The new case passed. Check the values, order and format of the submitted result."
    )
