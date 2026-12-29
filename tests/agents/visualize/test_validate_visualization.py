import pytest

from deeptutor.agents.visualize.utils import sanitize_mermaid_mindmap, validate_visualization

VALID_MINDMAP = """mindmap
  root((Cell biology))
    Organelles
      Mitochondria
    Transport
"""


def test_mindmap_validation_accepts_hierarchical_root() -> None:
    ok, error = validate_visualization(VALID_MINDMAP, "mindmap")

    assert ok is True, error
    assert error == ""


def test_mindmap_validation_rejects_wrong_keyword() -> None:
    ok, error = validate_visualization("graph TD\n  A-->B", "mindmap")

    assert ok is False
    assert "start with the `mindmap` keyword" in error


def test_mindmap_validation_requires_exact_keyword_case() -> None:
    ok, error = validate_visualization(
        "Mindmap\n  Root\n    Child",
        "mindmap",
    )

    assert ok is False
    assert "start with the `mindmap` keyword" in error


def test_mindmap_validation_rejects_multiple_roots() -> None:
    ok, error = validate_visualization(
        "mindmap\n  Root A\n    Child\n  Root B\n    Child",
        "mindmap",
    )

    assert ok is False
    assert "exactly one non-empty root" in error


def test_mindmap_validation_rejects_root_without_children() -> None:
    ok, error = validate_visualization("mindmap\n  Root only", "mindmap")

    assert ok is False
    assert "at least one child branch" in error


def test_mindmap_validation_rejects_markdown_fence() -> None:
    ok, error = validate_visualization(f"```mermaid\n{VALID_MINDMAP}```", "mindmap")

    assert ok is False
    assert "without a Markdown fence" in error


@pytest.mark.parametrize("code", ["mindmap", "mindmap\n  %% no nodes", "mindmap\n\n"])
def test_mindmap_validation_rejects_missing_root(code: str) -> None:
    ok, error = validate_visualization(code, "mindmap")
    assert ok is False
    assert "exactly one non-empty root" in error


def test_mindmap_validation_rejects_child_before_root() -> None:
    ok, error = validate_visualization("mindmap\n    Early child\n  Root\n    Child", "mindmap")
    assert ok is False
    assert "exactly one non-empty root" in error


@pytest.mark.parametrize(
    "fragment",
    [
        '<form onsubmit="return false"><input oninput="countChars()"><button>Check</button></form>',
        '<form onsubmit="grade()"><select></select></form>'
        """<button type="button" onclick="document.querySelector('form').requestSubmit()">Check</button>""",
        '<form onsubmit="grade()"><button hidden type="submit">Submit</button>'
        '<button type="button" onclick="hint()">Hint</button></form>',
        '<form onsubmit="event.preventDefault()"><button hidden>Submit</button>'
        '<button type="button" disabled onclick="grade()">Check</button></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" hidden onclick="grade()">Check</button></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" id="check">Check</button></form>'
        "<script>check.onclick = grade; check.onclick = null;</script>",
        '<form onsubmit="return false"><button hidden>Submit</button></form>'
        '<form><button type="button" onclick="grade()">Check</button></form>',
        '<form onsubmit="return false"><button>Check</button>'
        '<button type="button" onclick="hint()">Hint</button></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<fieldset disabled><button type="button" onclick="grade()">Check</button></fieldset></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<div hidden><input type="button" onclick="grade()"></div></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" onclick="this.form.requestSubmit()">Check</button></form>'
        "<script>document.forms[0].addEventListener('submit', grade);</script>",
        '<form id="quiz" onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" id="check">Check</button></form>'
        "<script>check.addEventListener('click', () => quiz.submit());</script>",
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" onclick="return false">Check</button></form>',
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<fieldset disabled><legend>First</legend><legend><button type="button" onclick="grade()">'
        "Check</button></legend></fieldset></form>",
        '<form id="quiz" onsubmit="return false"><button hidden>Submit</button>'
        """<button type="button" onclick="document.getElementById('quiz').requestSubmit()">Check</button></form>"""
        "<script>document.forms[0].addEventListener('submit', grade);</script>",
        '<form id="quiz" onsubmit="return false"><button hidden>Submit</button>'
        """<button type="button" onclick="document.querySelector('#quiz').submit()">Check</button></form>""",
        '<form id="quiz" onsubmit="return false"><button hidden>Submit</button>'
        '<button id="check" type="button">Check</button></form>'
        "<script>check.onclick = () => { document.querySelector('#quiz').requestSubmit(); return false; };</script>",
        '<form onsubmit="grade()"><input></form><button disabled onclick="grade()">Check</button>',
        '<form onsubmit="grade()"><input></form><button hidden onclick="grade()">Check</button>',
        '<form onsubmit="grade()"><input oninput="countChars()"></form>',
        '<form id="quiz"><input><button type="button" onclick="hint()">Hint</button></form>'
        "<script>quiz.addEventListener('submit', grade); quiz.addEventListener('submit', hint);</script>",
        '<form onsubmit="grade()"><button id="check" onclick="grade()">Check</button></form>'
        "<script>check.onclick = null;</script>",
        '<form onsubmit="grade()"><button>Check</button></form><button class="reset">Reset</button>'
        "<script>document.querySelector('.reset').onclick = resetQuiz;</script>",
        '<form onsubmit="grade()"><input></form><button type="button" onclick="hint()">Hint</button>',
        "<form><button>Check</button></form><script>document.addEventListener('submit', grade);</script>",
        '<section id="panel"><form><input></form></section>'
        "<script>panel.addEventListener('submit', grade);</script>",
        '<section id="panel"><form id="quiz"></form></section><button form="quiz">Check</button>'
        "<script>panel.addEventListener('submit', grade);</script>",
        '<form onsubmit="event.preventDefault(); grade()"><input oninput="countChars()">'
        '<button hidden type="submit">Submit</button></form>',
        '<form><input oninput="grade()"></form>'
        '<form onsubmit="event.preventDefault()"><input><button>Check</button></form>',
        '<form id="quiz" onsubmit="event.preventDefault()"><input oninput="hint()">'
        '<button hidden type="submit">Submit</button></form>'
        "<script>quiz.addEventListener('submit', grade);</script>",
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = grade; check.onclick = grade; check.onclick = hint;</script>",
        "<template><form></form></template><form><button>Check</button></form>"
        "<script>document.querySelector('form').onsubmit = grade;</script>",
        '<form onsubmit="grade()"><input type="date"></form>',
        '<form onsubmit="event.preventDefault(); grade()"><input>'
        '<button type="button" onclick="hint()">Hint</button></form>',
        "<form><input><button>Check</button></form>"
        "<script>document.querySelector('form').addEventListener('submit', grade);</script>",
        "<form><input></form><script>const quiz = document.querySelector('form'); "
        "quiz.onsubmit = grade;</script>",
        '<form id="quiz"><input><button type="button" onclick="hint()">Hint</button></form>'
        "<script>quiz.onsubmit = grade;</script>",
        '<form id="quiz"><input><button type="button">Hint</button></form>'
        "<script>quiz.onsubmit = e => { e.preventDefault(); grade(); };</script>",
        '<form onsubmit="grade()"><input><button type="button" onclick="hint()">Hint</button></form>',
        '<form id="quiz"><input><input type="button" value="Hint"></form>'
        "<script>quiz.onsubmit = grade;</script>",
        '<section id="other"><input></section><form onsubmit="grade()"><input></form>'
        "<script>other.oninput = hint;</script>",
        '<textarea><form onsubmit="grade()"></form></textarea>'
        '<form onsubmit="grade()"><button>Check</button></form>',
        '<div onclick="hint()"></div><form onsubmit="grade()"><button>Check</button></form>',
        '<form id="quiz"><button>Check</button></form>'
        "<script>const example = `text`; quiz.onsubmit = grade;</script>",
        '<form id="quiz"><button>Check</button></form>'
        '<script>document.getElementById("quiz").onsubmit = grade;</script>',
        '<form id="quiz"><button id="check">Check</button><button>Next</button></form>'
        "<script>check.onclick = grade; quiz.onsubmit = nextQuestion;</script>",
        '<form onsubmit="grade()"><button>Check</button></form>'
        '<button id="clear" type="button">Clear</button>'
        "<script>document.getElementById('clear').onclick = clearAnswers;</script>",
        '<form onsubmit="grade()"><input><button type="reset">Reset</button></form>',
        '<form onsubmit="grade()"><input></form><input type="range" id="slider">'
        "<script>slider.oninput = update;</script>",
        '<form id="a"></form><form id="b" onsubmit="grade()"><button>Check</button></form>'
        "<script>document.getElementById('a').onclick = reset;</script>",
        '<form id="q" onclick="help()" onsubmit="grade()"></form><button form="q">Grade</button>',
        '<form onsubmit="grade()"><input name="answer"></form>',
        '<form onsubmit="grade()"><input oninput="check.disabled=false">'
        '<button id="check" disabled>Check</button></form>',
        '<form onsubmit="grade()"><input type="submit"></form>',
        '<button form="quiz">Check</button><form id="quiz" onsubmit="grade()"></form>',
        '<form id="quiz"></form><button type="submit" form="quiz">Check</button>'
        '<script>document.querySelector("#quiz").addEventListener("submit", grade);</script>',
        '<form onsubmit="grade()"><input><button onclick="hint()">Check</button></form>',
        '<form onsubmit="grade()"><input><button disabled onclick="grade()">Check</button>'
        '<button type="button" onclick="hint()">Hint</button></form>',
        '<form onsubmit="grade()"><input disabled oninput="grade()"></form>',
        '<form onsubmit="grade()"><input onkeydown="hint()"></form>',
        '<form onsubmit="grade()"><input></form><script>document.onclick = hint;</script>',
        '<form onsubmit="grade()"><input type="radio">'
        '<button type="button" onclick="this.form.requestSubmit()">Check</button></form>',
        '<form onsubmit="log(); grade()"><button onclick="log()">Check</button></form>',
        "<form><button>Check</button></form>"
        "<script>document.forms[0].addEventListener('submit', grade);</script>",
        '<form onsubmit="grade()"><select onchange="this.form.requestSubmit()"></select></form>',
        '<form onsubmit="return false"><input oninput="this.form.requestSubmit()"><button hidden>Submit</button></form>',
        '<form onsubmit="grade()"><input><button type="button" onclick="/* grade() */ hint()">Hint</button></form>',
        '<form id="quiz"><input></form><script>/* bind */ quiz.onsubmit = grade;</script>',
        '<form id="q" onsubmit="grade()"><select></select></form><button type="button" onclick="q.requestSubmit()">Check</button>',
        '<form onsubmit="grade()"><input type="numeric"></form>',
        '<form id="q"><input></form><script>document.getElementById ("q").onsubmit = grade;</script>',
        '<form id="q"><input id="answer"></form><script>q.onsubmit=grade; answer.oninput=()=>grade;</script>',
    ],
)
def test_html_rejects_submit_only_quizzes(fragment: str) -> None:
    ok, error = validate_visualization(f"<body>{fragment}</body>", "html")
    assert not ok
    assert 'type="button"' in error


@pytest.mark.parametrize(
    "fragment",
    [
        '<form onsubmit="event.preventDefault()"><input id="answer">'
        '<button hidden type="submit">Submit</button>'
        '<button type="button" onclick="grade()">Check answer</button></form>',
        '<form id="quiz" onsubmit="return false"><input hidden type="submit"></form>'
        '<input form="quiz" type="button" id="check" value="Check">'
        "<script>check.addEventListener('click', grade);</script>",
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<div id="panel"><button type="button">Check</button></div></form>'
        "<script>panel.addEventListener('click', grade);</script>",
        '<form onsubmit="return false"><button hidden>Submit</button>'
        '<fieldset disabled><legend><input oninput="grade()"></legend></fieldset></form>',
        '<form onsubmit="grade()"><button onclick="this.form.requestSubmit(); grade()">Check</button></form>',
        '<form onsubmit="return false"><button hidden>Submit</button><button type="button" id="check">Check</button></form>'
        "<script>check.onclick = () => { check.form.requestSubmit(); grade(); };</script>",
        '<form onsubmit="return false"><div hidden><button>Submit</button></div>'
        '<button type="button" onclick="grade()">Check</button></form>',
        '<form id="quiz" onsubmit="return false"><button hidden>Submit</button>'
        '<button type="button" id="check">Check</button></form>'
        "<script>check.onclick = () => document.querySelector('#quiz').requestSubmit() || grade();</script>",
        '<form onsubmit="return false"><input type="radio" onchange="grade()"><button hidden>Submit</button></form>',
        '<form onsubmit="event.preventDefault()"><input type="checkbox" onchange="grade()">'
        "<button hidden>Submit</button></form>",
        '<form onsubmit="return false"><select onchange="grade()"></select><button hidden>Submit</button></form>',
        '<form onsubmit="grade()"><button class="check">Check</button></form>'
        "<script>document.querySelector('button.check').onclick = grade;</script>",
        '<form onsubmit="grade()"><input><button type="button" class="check">Check</button></form>'
        "<script>document.querySelector('.check').onclick = grade;</script>",
        '<form onsubmit="grade()"><button id="check">Check</button></form>'
        "<script>check.addEventListener('click', grade); check.onclick = null;</script>",
        '<form id="quiz"><input oninput="grade()"><button hidden>Check</button></form>'
        "<script>quiz.onsubmit = hint; quiz.onsubmit = e => e.preventDefault();</script>",
        '<form onsubmit="grade()"><input></form><button type="button" onclick="grade()">Check</button>',
        '<section id="panel"></section><form><button>Check</button></form>'
        "<script>panel.addEventListener('submit', grade);</script>",
        '<form onsubmit="event.preventDefault()"><input id="answer" oninput="grade()">'
        '<button hidden type="submit">Submit</button></form>'
        '<output id="score"></output><script>function grade() { score.textContent = "Correct"; }</script>',
        '<form onsubmit="return false"><input oninput="grade()"><button hidden>Submit</button></form>',
        '<form id="quiz"><input id="answer"><button hidden>Submit</button></form>'
        "<script>quiz.onsubmit = e => e.preventDefault(); "
        "answer.addEventListener('input', grade);</script>",
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = e => e.preventDefault()\ncheck.onclick = grade</script>",
        '<section id="panel"><form id="quiz"><input>'
        '<button type="button" id="check">Check</button></form></section>'
        "<script>quiz.onsubmit = grade; panel.addEventListener('click', e => { "
        "if (e.target.id === 'check') grade(); });</script>",
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = grade; check.addEventListener('click', grade); "
        "check.onclick = hint;</script>",
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = grade\ncheck.onclick = grade</script>",
        "<script type=\"module\">document.querySelector('input').oninput = grade;</script>"
        '<form onsubmit="grade()"><input></form>',
        '<template><form onsubmit="grade()"><button>Check</button></form></template>',
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = grade; check.addEventListener('click', grade); "
        "check.addEventListener('click', () => log());</script>",
        '<form onsubmit="event.preventDefault(); grade()"><input>'
        '<button type="button" onclick="grade()">Check</button></form>',
        '<form id="quiz"><input><button type="button" onclick="grade()">Check</button></form>'
        "<script>quiz.onsubmit = e => { e.preventDefault(); grade(); };</script>",
        '<form onsubmit="grade()"><input><button id="check" type="button">Check</button></form>'
        "<script>document.addEventListener('click', e => { if (e.target.id === 'check') grade(); });</script>",
        '<form onsubmit="event.preventDefault(); return false;"><input>'
        '<button type="button" onclick="grade()">Check</button></form>',
        '<form id="quiz"><input><button type="button" onclick="grade()">Check</button></form>'
        "<script>quiz.onsubmit = () => false;</script>",
        '<form onsubmit="grade()"><input><button type="button" onclick="grade()">Check</button></form>',
        '<form id="quiz"><input><button type="button" id="check">Check</button></form>'
        "<script>quiz.onsubmit = grade; check.onclick = grade;</script>",
        '<form onsubmit="grade()"><input></form>'
        "<script>document.querySelector('input').addEventListener('keydown', gradeOnEnter);</script>",
        '<form id="quiz"><input><button type="button" onclick="grade()">Check</button></form>'
        "<script>quiz.addEventListener('submit', e => { e.preventDefault(); });</script>",
        '<form id="quiz"><input><button type="button" onclick="grade()">Check</button></form>'
        "<script>quiz.onsubmit = function (e) { e.preventDefault() };</script>",
        '<form onsubmit="grade()"><input></form>'
        "<script>document.body.addEventListener('keydown', gradeOnEnter);</script>",
        '<form onsubmit="grade()"><input></form><script>document.body.oninput = grade;</script>',
        '<div onclick="grade()"><form onsubmit="event.preventDefault()">'
        "<button>Check</button></form></div>",
        '<form onsubmit="event.preventDefault()"><input></form>'
        "<script>document.addEventListener('input', grade);</script>",
        '<form onsubmit="grade()"><input></form>'
        "<script>document.addEventListener('input', grade);</script>",
        '<section id="panel"><form onsubmit="grade()"><input></form></section>'
        "<script>panel.onkeydown = grade;</script>",
        '<div onkeydown="grade()"><form onsubmit="grade()"><input></form></div>',
        '<form onsubmit="grade()"><input></form><script>window.onkeyup = grade;</script>',
        '<form id="quiz"><button>Check</button></form>'
        "<script>const example = `\nquiz.onsubmit = grade;\n`;</script>",
        '<textarea><form onsubmit="grade()"><button>Check</button></form></textarea>',
        '<form id="quiz"><button id="check">Check</button></form>'
        "<script>document.getElementById('check').addEventListener('click', grade); "
        "quiz.onsubmit = e => e.preventDefault();</script>",
        '<form id="quiz"><button id="check">Check</button></form>'
        "<script>const btn = document.querySelector('#check'); btn.onclick = grade; "
        "quiz.onsubmit = e => e.preventDefault();</script>",
        '<form id="quiz"><button>Check</button></form>'
        "<script>quiz.onsubmit = e => e.preventDefault(); "
        "document.querySelector('button').onclick = grade;</script>",
        '<form id="quiz"><button>Check</button></form>'
        "<script>quiz.onsubmit = e => e.preventDefault(); "
        "document.addEventListener('click', grade);</script>",
        '<form onsubmit="return false"><button>Check</button></form>'
        "<script>const btn = document.querySelector('button'); btn.onclick = grade;</script>",
        '<form onsubmit="return false"><input oninput="grade()"></form>',
        '<form onsubmit="event.preventDefault()"><input oninput="grade()"></form>',
        '<form onsubmit="event.preventDefault()"><input id="answer"></form>'
        "<script>answer.oninput = grade;</script>",
        '<form onsubmit="event.preventDefault()" onclick="grade()"><button>Check</button></form>',
        '<form id="quiz"><button>Check</button></form>'
        "<script>/*\nquiz.onsubmit = grade;\n*/</script>",
        '<form onsubmit="event.preventDefault()" onkeydown="grade()"><input></form>',
        '<form onsubmit="return false"><input onkeydown="grade()"></form>',
        '<form onsubmit="grade()"></form><form><button>Next</button></form>',
        '<form id="quiz"><button type="submit">Check</button></form>'
        '<script>const example = "quiz.onsubmit = grade"; // quiz.onsubmit = grade;</script>',
        '<form id="a"><button type="button">Check</button></form>'
        '<form id="b"><button>Next</button></form>'
        "<script>a.onsubmit = grade;</script>",
        '<form id="quiz"><button onclick="grade()">Check</button></form>'
        "<script>quiz.onsubmit = e => e.preventDefault();</script>",
        '<form id="quiz"><button>Check</button></form>'
        '<script type="application/json">{"example":"quiz.onsubmit = grade"}</script>',
        '<form onsubmit="grade()"><input><button hidden>Submit</button></form>'
        '<button type="button" onclick="grade()">Check</button>',
        '<form onsubmit="grade()"><input><select onchange="grade()"></select></form>',
        '<form id="quiz"><input><button type="button" onclick="grade()">Check</button></form>'
        "<script>quiz.addEventListener('submit', e => e.preventDefault(), false);</script>",
        '<form onsubmit="grade()"><button onclick="if (this.form.reportValidity()) grade()">'
        "Check</button></form>",
        '<form onsubmit="grade()"><button hidden>Submit</button>'
        '<button onclick="grade()">Check</button></form>',
        '<form onsubmit="return false"><input><button hidden>Submit</button></form><button type="button" onclick="grade()">Check</button>',
        '<form id="quiz"><input id="answer"></form><script>quiz.onsubmit = grade; '
        "answer.oninput = () => { if (!answer.value) { return; } grade(); };</script>",
        '<form onsubmit="gradeOnEnter()"><input onkeydown="gradeOnEnter()"></form>',
        '<form id="q"><input><button type="button" id="check">Check</button></form><script>q.onsubmit=submit; check.onclick=submit;</script>',
        '<form id="q"><input><button hidden>Submit</button><button type="button" onclick="grade()">Check</button></form><script>q.onsubmit = function handleSubmit(e) { e.preventDefault(); grade(); };</script>',
    ],
)
def test_html_accepts_independent_interactions(fragment: str) -> None:
    ok, error = validate_visualization(f"<body>{fragment}</body>", "html")
    assert ok, error


@pytest.mark.parametrize("submitter", ["hidden", "disabled"])
@pytest.mark.parametrize("click_handler", ["grade()", "hint()", "this.form.requestSubmit()"])
def test_html_unavailable_submitter_with_local_button(submitter: str, click_handler: str) -> None:
    html = (
        '<body><form onsubmit="event.preventDefault(); grade()"><input id="answer">'
        f'<button {submitter} type="submit">Submit</button>'
        f'<button type="button" onclick="{click_handler}">Check answer</button>'
        "</form></body>"
    )
    ok, _ = validate_visualization(html, "html")
    assert ok is (click_handler == "grade()")


def test_html_disabled_submitter_with_cancellation_only_and_local_grading() -> None:
    html = (
        '<body><form onsubmit="event.preventDefault()"><input id="answer">'
        '<button disabled type="submit">Submit</button>'
        '<button type="button" onclick="grade()">Check answer</button></form></body>'
    )
    assert validate_visualization(html, "html")[0]


def test_html_form_validation_requests_simpler_markup_at_depth_limit() -> None:
    nested = (
        "<div>" * 128 + '<form onsubmit="grade()"><button>Check</button></form>' + "</div>" * 128
    )
    ok, error = validate_visualization(nested, "html")
    assert not ok
    assert "Simplify" in error


@pytest.mark.parametrize("target", ["f", "document.forms[0]", "document.forms[ 0 ]"])
def test_standalone_submit_target(target: str) -> None:
    html = (
        '<body><form id="quiz" onsubmit="grade()"><select></select></form>'
        '<button type="button" id="check">Check</button>'
        "<script>const f = document.getElementById('quiz');"
        f"check.onclick = () => {target}.requestSubmit();</script></body>"
    )
    assert not validate_visualization(html, "html")[0]


@pytest.mark.parametrize("kind", ["radio", "checkbox"])
@pytest.mark.parametrize(
    ("handler", "submitter", "expected"),
    [
        ("this.form.requestSubmit()", "", False),
        ("grade()", "<button hidden>Submit</button>", True),
        ("hint()", "<button hidden>Submit</button>", False),
    ],
)
def test_choice_click_grading(kind: str, handler: str, submitter: str, expected: bool) -> None:
    html = (
        f'<body><form onsubmit="grade()"><input type="{kind}" onclick="{handler}">'
        f"{submitter}</form></body>"
    )
    assert validate_visualization(html, "html")[0] is expected


@pytest.mark.parametrize("handler", ["this.form.requestSubmit()", "this.form.submit()"])
def test_unrelated_reset_cannot_rescue_forwarding_button(handler: str) -> None:
    html = (
        '<body><form onsubmit="return false"><button hidden>Submit</button>'
        f'<button type="button" onclick="{handler}">Check</button></form>'
        '<button type="button" onclick="resetQuiz()">Reset</button></body>'
    )
    assert not validate_visualization(html, "html")[0]


def test_standalone_forwarding_keeps_its_target_separate_from_reset() -> None:
    html = (
        '<body><form id="quiz" onsubmit="return false"><button hidden>Submit</button></form>'
        '<button type="button" onclick="f.requestSubmit()">Check</button>'
        '<button type="button" onclick="resetQuiz()">Reset</button>'
        "<script>const f = document.forms[0];</script></body>"
    )
    assert not validate_visualization(html, "html")[0]


def test_standalone_forwarding_to_different_form_does_not_block_local_grading() -> None:
    html = (
        '<body><form id="quiz" onsubmit="grade()"><select></select></form>'
        '<form id="other"></form><button type="button" onclick="document.forms[1].requestSubmit()">Next</button>'
        "</body>"
    )
    assert validate_visualization(html, "html")[0]


DIRTY_ISSUE_3716_MINDMAP = """mindmap
  root((计算专题核心技巧))
    nodeChai[拆项]:::chai
      chai1[分裂项法]
    integers[整数]:::numClass
    fractionsDecimals[小数与分数] :::numClass
classDef chai fill:#1f77b4,color:#fff,stroke:#333,stroke-width:2px
classDef numClass fill:#2ca02c,color:#fff
class root rootClass;
class integers,fractionsDecimals numClass;
style root fill:#f9f,stroke:#333,stroke-width:2px
linkStyle 0 stroke:#ff3,stroke-width:4px
"""

FLOWCHART_WITH_STYLING = """flowchart TD
  A[Start]:::primary --> B[End]
  classDef primary fill:#1f77b4,color:#fff,stroke:#333,stroke-width:2px
  class B primary;
  style A stroke:#333
  linkStyle 0 stroke:#666
"""


def test_sanitize_mermaid_mindmap_strips_flowchart_directives_and_inline_classes() -> None:
    cleaned = sanitize_mermaid_mindmap(DIRTY_ISSUE_3716_MINDMAP)

    assert cleaned == (
        "mindmap\n"
        "  root((计算专题核心技巧))\n"
        "    nodeChai[拆项]\n"
        "      chai1[分裂项法]\n"
        "    integers[整数]\n"
        "    fractionsDecimals[小数与分数]\n"
    )
    assert sanitize_mermaid_mindmap(cleaned) == cleaned
    assert validate_visualization(cleaned, "mermaid") == (True, "")
    assert validate_visualization(cleaned, "mindmap") == (True, "")


@pytest.mark.parametrize("render_type", ["mermaid", "mindmap"])
@pytest.mark.parametrize(
    "dirty",
    [
        "mindmap\n  root((Topic))\n    nodeChai[拆项]:::chai\n      chai1[分裂项法]",
        "mindmap\n  root((Topic))\n    nodeA[A]\nclassDef chai fill:#1f77b4,color:#fff",
        "mindmap\n  root((Topic))\n    nodeA[A]\nclass root rootClass;",
        "mindmap\n  root((Topic))\n    a[A]\n    b[B]\nclass a,b numClass;",
        "mindmap\n  root((Topic))\n    nodeA[A]\nstyle root fill:#f9f,stroke:#333",
        "mindmap\n  root((Topic))\n    nodeA[A]\nlinkStyle 0 stroke:#333",
    ],
)
def test_validation_rejects_unsanitized_flowchart_syntax_in_mindmap(
    render_type: str, dirty: str
) -> None:
    ok, error = validate_visualization(dirty, render_type)

    assert ok is False
    assert "flowchart styling" in error


def test_mermaid_validation_enforces_mindmap_structure() -> None:
    ok, error = validate_visualization(
        "mindmap\n  Root A\n    Child\n  Root B\n    Child",
        "mermaid",
    )
    assert ok is False
    assert "exactly one non-empty root" in error


def test_sanitize_mermaid_mindmap_handles_indented_directives_and_variants() -> None:
    dirty = """---
title: Fractions
---
%% generated by planner
mindmap
  classDef highlight fill:#ffe,stroke:#333
  root((Fractions)):::rootClass
    nodeA[Add]:::highlight:::bold
    nodeB[Subtract]:::highlight bold;
    Plain label:::highlight
      :::highlight
    class nodeA highlight
    class nodeA, nodeB highlight
    style nodeA fill:#eee,color:#111
    linkStyle default stroke:#999
"""
    cleaned = sanitize_mermaid_mindmap(dirty)

    assert cleaned == (
        "---\n"
        "title: Fractions\n"
        "---\n"
        "%% generated by planner\n"
        "mindmap\n"
        "  root((Fractions))\n"
        "    nodeA[Add]\n"
        "    nodeB[Subtract]\n"
        "    Plain label\n"
    )
    assert validate_visualization(cleaned, "mermaid") == (True, "")


def test_sanitize_mermaid_mindmap_leaves_flowcharts_unchanged() -> None:
    assert sanitize_mermaid_mindmap(FLOWCHART_WITH_STYLING) == FLOWCHART_WITH_STYLING
    assert validate_visualization(FLOWCHART_WITH_STYLING, "mermaid") == (True, "")


def test_sanitize_mermaid_mindmap_preserves_legitimate_nodes_and_colons() -> None:
    valid = """mindmap
  root((Python OOP))
    ::icon(fa fa-book)
    object[Object]
    Classes
      class hierarchy
      class inheritance rules
      class object model
      style guide
        PEP 8
      C++ std::vector
      node["literal:::inside"]
      nodeComment[Comment] %% mention :::literal
      Highlighted node
        :::urgent
"""
    assert sanitize_mermaid_mindmap(valid) == valid
    assert validate_visualization(valid, "mermaid") == (True, "")
    assert validate_visualization(valid, "mindmap") == (True, "")


@pytest.mark.parametrize(
    "valid",
    [
        "mindmap\n  style guide for Python\n    PEP 8\n    Black\n",
        "mindmap\n  class design patterns\n    Factory\n    Singleton\n",
        "mindmap\n  classDef overview\n    Syntax\n    Examples\n",
        "mindmap\n  linkStyle overview\n    Syntax\n    Examples\n",
    ],
)
def test_sanitize_mermaid_mindmap_preserves_root_starting_with_styling_keyword(
    valid: str,
) -> None:
    assert sanitize_mermaid_mindmap(valid) == valid
    assert validate_visualization(valid, "mermaid") == (True, "")
    assert validate_visualization(valid, "mindmap") == (True, "")


@pytest.mark.parametrize(
    "valid",
    [
        "mindmap\n  root((CSS Vocabulary))\n    classDef syntax\n    Other\n",
        "mindmap\n  root((CSS Vocabulary))\n    linkStyle syntax\n    Other\n",
        "mindmap\n  root((CSS Vocabulary))\n    classDef syntax\n    linkStyle syntax\n    Other\n",
        (
            "mindmap\n"
            "  root((Mermaid Reference))\n"
            "    classDef syntax\n"
            "      fill color\n"
            "    linkStyle syntax\n"
            "      stroke width\n"
            "    classDef\n"
            "    linkStyle\n"
            "    style\n"
            "    class\n"
        ),
        (
            "mindmap\n"
            "  root((Syntax Notes))\n"
            "    classDef syntax: basics\n"
            "    classDef syntax note: important\n"
            "    classDef syntax background: history of Mermaid\n"
            "    linkStyle default\n"
            "    linkStyle 0\n"
            "    linkStyle 0 note: edge zero\n"
            "    style guide: PEP 8\n"
            "    style guide rules: PEP 8\n"
            "    style color: red\n"
            "    style topic color: explanation of color theory\n"
            "    class A, B overview\n"
            "    class Mammalia, Aves taxonomy\n"
            "    Mermaid :::class syntax\n"
            "    Use :::class for custom styles\n"
            "    stats:::arima\n"
        ),
        'mindmap\n  root((Topic))\n    id["`Line 1\n    classDef chai fill:#fff`"]\n',
        'mindmap\n  root((Topic))\n    id["Line 1\nclassDef chai fill:#fff"]\n',
    ],
)
def test_sanitize_mermaid_mindmap_preserves_parser_valid_keyword_labels(valid: str) -> None:
    assert sanitize_mermaid_mindmap(valid) == valid
    assert validate_visualization(valid, "mermaid") == (True, "")
    assert validate_visualization(valid, "mindmap") == (True, "")


def test_sanitize_mermaid_mindmap_keeps_keyword_labels_while_stripping_real_directives() -> None:
    mixed = """mindmap
  root((Mermaid Styling))
    classDef syntax
    linkStyle syntax
    5" screen
    nodeA[Example]:::hl
classDef hl fill:#1f77b4,color:#fff
linkStyle 0 stroke:#333
"""
    ok_raw, error_raw = validate_visualization(mixed, "mermaid")
    assert ok_raw is False
    assert "flowchart styling" in error_raw

    cleaned = sanitize_mermaid_mindmap(mixed)
    assert cleaned == (
        "mindmap\n"
        "  root((Mermaid Styling))\n"
        "    classDef syntax\n"
        "    linkStyle syntax\n"
        '    5" screen\n'
        "    nodeA[Example]\n"
    )
    assert validate_visualization(cleaned, "mermaid") == (True, "")
    assert validate_visualization(cleaned, "mindmap") == (True, "")


def test_sanitize_mermaid_mindmap_strips_complex_css_shapes_and_multi_classdef() -> None:
    dirty = """mindmap
classDef c1,c2 fill:rgba(0, 0, 0, 0.5),stroke:#333 !important;
  root((Shapes)):::c1
    a[Square]:::c1
    b(Round):::c2
    c{{Hex}}:::c1
    d)Cloud(:::c2
    e))Bang((:::c1
    classDef fontStyle font-family: "Helvetica Neue", Arial, sans-serif, stroke-dasharray: 5, 5
    class a,b customClass
    class a anotherClass;
    linkStyle default interpolate basis stroke:#999
    linkStyle 0,1 interpolate linear
"""
    ok_raw, error_raw = validate_visualization(dirty, "mermaid")
    assert ok_raw is False
    assert "flowchart styling" in error_raw

    cleaned = sanitize_mermaid_mindmap(dirty)
    assert cleaned == (
        "mindmap\n"
        "  root((Shapes))\n"
        "    a[Square]\n"
        "    b(Round)\n"
        "    c{{Hex}}\n"
        "    d)Cloud(\n"
        "    e))Bang((\n"
    )
    assert validate_visualization(cleaned, "mermaid") == (True, "")
    assert validate_visualization(cleaned, "mindmap") == (True, "")


@pytest.mark.parametrize(
    "broken",
    [
        "mindmap\n  Root A\n    Child\n  style guide\n",
        "mindmap\n  Root A\n    Child\n  class object model\n",
    ],
)
def test_sanitize_mermaid_mindmap_does_not_silently_delete_duplicate_keyword_roots(
    broken: str,
) -> None:
    assert sanitize_mermaid_mindmap(broken) == broken
    ok, error = validate_visualization(broken, "mermaid")
    assert ok is False
    assert "exactly one non-empty root" in error


def test_sanitize_mermaid_mindmap_handles_header_comments_inline_variants_and_unicode_ids() -> None:
    dirty = """mindmap %% overview
  root((计算专题))
    1[第一步]:::chai,bold
    拆项[拆项法]:::chai %% highlight branch
    nodeA[凑整]:::chai;
classDef chai fill:#1f77b4,color:#fff
classDef focus;
class 1 highlight;
class 拆项 highlight;
class nodeA chai,bold;
style 1 fill:#f9f,stroke:#333
style 拆项 fill:#eee,color:#111
"""
    ok_raw, error_raw = validate_visualization(dirty, "mermaid")
    assert ok_raw is False
    assert "flowchart styling" in error_raw

    cleaned = sanitize_mermaid_mindmap(dirty)
    assert cleaned == (
        "mindmap %% overview\n"
        "  root((计算专题))\n"
        "    1[第一步]\n"
        "    拆项[拆项法] %% highlight branch\n"
        "    nodeA[凑整]\n"
    )
    assert validate_visualization(cleaned, "mermaid") == (True, "")
    assert validate_visualization(cleaned, "mindmap") == (True, "")


@pytest.mark.parametrize(
    "broken",
    [
        "mindmap\n  :::orphan\n  root((Topic))\n    Child",
        "mindmap\n  ::icon(fa fa-book)\n  root((Topic))\n    Child",
    ],
)
def test_mindmap_validation_rejects_decorator_before_root(broken: str) -> None:
    ok, error = validate_visualization(broken, "mermaid")
    assert ok is False
    assert "must appear after a node" in error
