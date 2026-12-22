import pytest

from deeptutor.agents.visualize.utils import validate_visualization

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
    ],
)
def test_html_accepts_independent_interactions(fragment: str) -> None:
    ok, error = validate_visualization(f"<body>{fragment}</body>", "html")
    assert ok, error
