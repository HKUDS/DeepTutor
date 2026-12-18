import test from "node:test";
import assert from "node:assert/strict";
import {
  hasBareLatexTrigger,
  hasInlineMathCandidate,
  normalizeMathMarkup,
} from "../lib/latex-normalize";
import { hasMarkdownMath } from "../lib/latex";

// ---------------------------------------------------------------------------
// formulas the model did not delimit at all
// ---------------------------------------------------------------------------

test("bare LaTeX in Chinese prose is wrapped", () => {
  assert.equal(
    normalizeMathMarkup("反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。"),
    "反演律 $\\overline{A+B}=\\bar{A}\\bar{B}$ 必须熟练。",
  );
  assert.equal(
    normalizeMathMarkup("则 \\frac{a}{b} = c 成立。"),
    "则 $\\frac{a}{b} = c$ 成立。",
  );
  assert.equal(
    normalizeMathMarkup("答案是 \\boxed{42}。"),
    "答案是 $\\boxed{42}$。",
  );
});

test("bare LaTeX stops at the first English word", () => {
  assert.equal(
    normalizeMathMarkup("The value \\alpha is large here."),
    "The value $\\alpha$ is large here.",
  );
});

test("a control character left by JSON escape decoding becomes a backslash", () => {
  // `\begin` in a tool argument decoded as JSON is U+0008 + "egin".
  const corrupted = "\u0008egin{pmatrix} 0.5 & 0.5 \\\\ 0.5 & 0.5 \\end{pmatrix}";

  const result = normalizeMathMarkup(corrupted);

  assert.ok(result.includes("\\begin{pmatrix}"), result);
  assert.ok(!result.includes("\u0008"), result);
  assert.ok(result.includes("$$\n\\begin{pmatrix}"), result);
});

test("a control character that does not hide a LaTeX command is left alone", () => {
  // A form feed between extracted PDF pages, not a mangled `\f…` command.
  const text = "第一页结束\u000CChapter 2 begins here.";
  assert.equal(normalizeMathMarkup(text), text);
});

test("a bare environment is promoted to display math exactly once", () => {
  const result = normalizeMathMarkup(
    "\\begin{aligned}\na &= b \\\\\nc &= d\n\\end{aligned}",
  );

  assert.ok(result.includes("$$\n\\begin{aligned}"));
  assert.ok(
    !result.includes("$\\begin{aligned}$"),
    "the environment must not also be wrapped as inline math",
  );
});

test("bare LaTeX inside a table cell stays inside its cell", () => {
  assert.equal(
    normalizeMathMarkup("| 公式 | 说明 |\n| --- | --- |\n| \\sqrt{x^2+1} | 模长 |"),
    "| 公式 | 说明 |\n| --- | --- |\n| $\\sqrt{x^2+1}$ | 模长 |",
  );
});

test("a trigger inside an open group or script does not split the expression", () => {
  // `\tau` is an operand of the superscript group, not the start of a formula.
  // Wrapping from the command would put a `$` inside `{…}` (`x^{($\tau)$}`)
  // and break the surrounding expression.
  assert.equal(normalizeMathMarkup("x^{(\\tau)}"), "x^{(\\tau)}");
  assert.equal(normalizeMathMarkup("x^\\tau"), "x^\\tau");
  assert.equal(normalizeMathMarkup("x^{2\\tau}"), "x^{2\\tau}");
  // A top-level trigger later on the line still wraps normally; the open group
  // ahead of it stays byte-for-byte intact.
  assert.equal(
    normalizeMathMarkup("\\t p_x^{(\\tau)}=\\prod_j \\t p_x'^{(j)}"),
    "\\t p_x^{(\\tau)}=$\\prod_j \\t p_x'^{(j)}$",
  );
});

test("bare single-letter scripts in question stems and options render as math (#2805)", () => {
  const cases = [
    ["谐振频率 f_0 = 20 MHz，品质因数 Q_0 = 100，通频带 B_{0.707} = 0.4 MHz。",
      "谐振频率 $f_0$ = 20 MHz，品质因数 $Q_0$ = 100，通频带 $B_{0.707}$ = 0.4 MHz。"],
    ["R'_L = 0.3125 kΩ，p_2 = 1/4", "$R'_L$ = 0.3125 kΩ，$p_2$ = 1/4"],
    ["f_0", "$f_0$"],
    ["a_1 + b_2", "$a_1$ + $b_2$"],
    ["x^2 + y^{12}", "$x^2$ + $y^{12}$"],
    ["x_i^2", "$x_i^2$"],
    ["| B_{0.707} | Q_L |", "| $B_{0.707}$ | $Q_L$ |"],
  ];
  for (const [input, expected] of cases) {
    assert.equal(hasMarkdownMath(input), true, input);
    assert.equal(normalizeMathMarkup(input), expected, input);
    assert.equal(normalizeMathMarkup(expected), expected, input);
  }
});

test("an uppercase scripted symbol applied to an argument is maths", () => {
  // A mastery option written as plain text: `F_L(u)` is a distribution
  // function applied to an argument, not an identifier. The lowercase form is
  // usually a code call and must stay as written.
  const option =
    "ψ(u)=P(L>u)=1-F_L(u)，ψ(0)=1/(1+θ)，且 N 服从参数为 θ/(1+θ) 的几何分布";
  assert.equal(hasMarkdownMath(option), true);
  assert.equal(
    normalizeMathMarkup(option),
    "ψ(u)=P(L>u)=1-$F_L$(u)，ψ(0)=1/(1+θ)，且 N 服从参数为 θ/(1+θ) 的几何分布",
  );
  assert.equal(normalizeMathMarkup("call f_0() now"), "call f_0() now");
  assert.equal(hasMarkdownMath("call f_0() now"), false);
  // An uppercase name with a numeric script is an identifier, not a formula.
  assert.equal(normalizeMathMarkup("call E_1() and X_1()"), "call E_1() and X_1()");
  assert.equal(hasMarkdownMath("call E_1()"), false);
  assert.equal(normalizeMathMarkup("type-D_1"), "type-D_1");
  // A plain relative path is still a path, even with one separator.
  assert.equal(normalizeMathMarkup("X_1/foo"), "X_1/foo");
  assert.equal(hasMarkdownMath("X_1/foo"), false);
});

test("bare-script recovery preserves code, paths, links and ordinary identifiers", () => {
  for (const input of [
    "user_id report_2026 MAX_LEN snake_case foo_bar_baz",
    "a_1.txt x^2.png ./a_1 ../a_1 /tmp/a_1 C:\\tmp\\a_1",
    "https://example.com/a_1?q=x^2#b_2",
    "[a_1](https://example.com/b_2) ![x^2](images/a_1.png)",
    "<https://example.com/a_1> <span data-id=\"a_1\">plain</span>",
    "`f_0` and ``x_i^2``",
    "```python\nf_0 = x_i ** 2\n```",
    "~~~text\nf_0 x^2\n~~~",
    "    f_0 = x_i ** 2",
    ">     x_1 = 2",
    "- ```js\n  x_1 = 2\n  ```",
    "[label][link]\n\n[link]: a_1",
    '[link]: foo.html "x_1"',
    "a_1_more foo_a_1 a_12b a__1 a^^2",
    "éx_1 αx_1 变量x_1 foo:x_1 x_1: value",
    '{"x_1": 2} call f_0() or obj.x_1',
    "x_{unfinished x_{a+b} x_{12",
    "a\\_1",
  ]) {
    assert.equal(normalizeMathMarkup(input), input, input);
    assert.equal(hasMarkdownMath(input), false, input);
  }
  const mixed = "f_0, `x_i` and [a_1](https://example.com/b_2), user_id";
  assert.equal(normalizeMathMarkup(mixed), "$f_0$, `x_i` and [a_1](https://example.com/b_2), user_id");
  assert.equal(normalizeMathMarkup("@@DTMASKSCRIPT_CODE0@@ f_0"), "@@DTMASKSCRIPT_CODE0@@ $f_0$");
  assert.equal(normalizeMathMarkup("`$5` and f_0"), "`$5` and $f_0$");
  assert.equal(normalizeMathMarkup("$x_i$ and f_0"), "$x_i$ and $f_0$");
});

// ---------------------------------------------------------------------------
// formulas the model put in a code span
// ---------------------------------------------------------------------------

test("a code span holding only LaTeX becomes maths", () => {
  assert.equal(
    normalizeMathMarkup("反演律 `\\overline{A+B}=\\bar{A}\\bar{B}` 必须熟练。"),
    "反演律 $\\overline{A+B}=\\bar{A}\\bar{B}$ 必须熟练。",
  );
  assert.equal(
    normalizeMathMarkup("公式 `$\\bar{A}$` 如上。"),
    "公式 $\\bar{A}$ 如上。",
  );
});

test("a code span holding code stays code", () => {
  for (const input of [
    "用 `$PATH` 变量。",
    "运行 `npm run dev` 启动。",
    "注意 `a[i] = b + 1` 这一行。",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }
});

test("a statistics name only reads as maths when it is called", () => {
  // `var` is a keyword in a page that also has real maths, not Var(X).
  const code = "设 $x$ 为变量，代码写成 `var x = 1`。";
  assert.equal(normalizeMathMarkup(code), code);
  assert.equal(normalizeMathMarkup("方差 $Var (N)$ 与 $Cov(X, Y)$。"), "方差 $Var (N)$ 与 $Cov(X, Y)$。");
  // Actuarial notation calls the same names with brackets; those spans are
  // formulas too, not prose whose dollars need escaping.
  assert.equal(normalizeMathMarkup("方差 $Var[X]=9$。"), "方差 $Var[X]=9$。");
  assert.equal(normalizeMathMarkup("$Cov[X, Y]$ 与 $Var[X+Y]$。"), "$Cov[X, Y]$ 与 $Var[X+Y]$。");
});

// ---------------------------------------------------------------------------
// backslashes that are not maths
// ---------------------------------------------------------------------------

test("paths, regexes and Markdown escapes are left alone", () => {
  for (const input of [
    "把文件放到 C:\\Users\\frank\\Desktop 目录。",
    "用 \\d+ 匹配数字。",
    "字面 \\*星号\\* 与 \\_下划线\\_。",
    "参考文献 \\[1\\] 指出该结论。",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }
});

test("fenced code is never rewritten", () => {
  const input = "```tex\n\\(x+y\\)\n```";
  assert.equal(normalizeMathMarkup(input), input);
});

test("an info-bearing inner fence line does not close the block", () => {
  // The inner ```tex line carries an info string, so per CommonMark it is code
  // content, not a closing fence. The whole input is one code block and must
  // pass through untouched.
  const input = "```text\n```tex\n\\(x+y\\)\n```";
  assert.equal(normalizeMathMarkup(input), input);
});

// ---------------------------------------------------------------------------
// delimiters the model chose instead of $
// ---------------------------------------------------------------------------

test("backslash delimiters become dollars without padding", () => {
  assert.equal(
    normalizeMathMarkup("由此可得 \\( x + y = z \\) 成立。"),
    "由此可得 $x + y = z$ 成立。",
  );
  assert.equal(
    normalizeMathMarkup("由 \\(a\\) 到 \\(b\\)，再到 \\(c\\)。"),
    "由 $a$ 到 $b$，再到 $c$。",
  );
});

test("a doubly-escaped delimiter is repaired", () => {
  assert.equal(
    normalizeMathMarkup("由此可得 \\\\(x+y\\\\) 成立。"),
    "由此可得 $x+y$ 成立。",
  );
});

test("an inline paren formula never merges two table cells", () => {
  const input = "| \\(a | b\\) |\n| --- |\n| x |";
  assert.equal(normalizeMathMarkup(input), input);
});

test("a loose $ pair around LaTeX is tightened, not wrapped again", () => {
  // A fill-in-the-blank question: the model closes the formula before the
  // blank, with a space. The bare-LaTeX pass used to wrap the body a second
  // time, giving `$$\lim … =$ $`, a display block that never closes.
  assert.equal(
    normalizeMathMarkup("si ha $\\lim_{n \\to +\\infty} a_n = $ ____."),
    "si ha $\\lim_{n \\to +\\infty} a_n =$ ____.",
  );
  assert.equal(
    normalizeMathMarkup("Let $a_n = \\frac{1}{n}$, so $ \\lim a_n = $ ____."),
    "Let $a_n = \\frac{1}{n}$, so $\\lim a_n =$ ____.",
  );
});

test("a loose $ pair is tightened rather than dropped", () => {
  assert.equal(
    normalizeMathMarkup("由此 $ x + y $ 成立。"),
    "由此 $x + y$ 成立。",
  );
});

// ---------------------------------------------------------------------------
// dollars that are money
// ---------------------------------------------------------------------------

test("currency is escaped so remark-math cannot swallow it", () => {
  assert.equal(
    normalizeMathMarkup("价格 $100 起，另加 $20 运费和 $5 税。"),
    "价格 \\$100 起，另加 \\$20 运费和 $5 税。",
  );
  assert.equal(
    normalizeMathMarkup("It costs $5 and the value of $x$ is 2."),
    "It costs \\$5 and the value of $x$ is 2.",
  );
  // Statistics names are English words too: between two prices they are prose.
  assert.equal(
    normalizeMathMarkup("Salaries: $52k mean, $48k median."),
    "Salaries: \\$52k mean, $48k median.",
  );
});

test("real formulas survive the same pass", () => {
  for (const input of [
    "设 $x^2+y^2=z^2$ 成立。",
    "设 $x$ 为变量，$y$ 为常量。",
    "$\\text{速度} = \\frac{s}{t}$",
    "已知 $速度 = 路程/时间$ 求解。",
    "求 $N$ 的方差 $Var(N)$。",
    "> 方差 $Var(N)$ 已知。",
    "统计量 $Cov(X,Y)$ 与 $Corr(X,Y)$。",
    "每次理赔额 $X$ 相互独立，$E[X]=4$，$Var[X]=9$。",
    "$$\n\\overline{A+B}=\\bar{A}\\bar{B}\n$$",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }
});

test("a bare abbreviation in dollars is maths, not prose", () => {
  // A mastery stem wrote "均方误差 $MSE$". `MSE` has no lowercase word for
  // `wordsAreMath` to recognise and no LaTeX command for the structure test to
  // settle, so the opening dollar was escaped and the learner saw `$MSE$` as
  // raw source instead of the abbreviation.
  const stem =
    "原样本有 4 个观测值 $1,3,5,7$，样本均值 $\\bar x=4$。用 Bootstrap 估计均值估计量的均方误差 $MSE$。";
  assert.equal(normalizeMathMarkup(stem), stem);
  assert.equal(hasInlineMathCandidate("$MSE$"), true);
  assert.equal(hasMarkdownMath("$MSE$"), true);

  for (const input of [
    "$MSE$",
    "报告 $RMSE$、$MLE$、$AIC$ 与 $ANCOVA$。",
    "$MSE(x)$",
    "$MSE (x)$",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }

  // A phrase of capitalised words is still prose, not one long symbol.
  assert.equal(normalizeMathMarkup("$THIS IS PROSE$"), "\\$THIS IS PROSE$");
});

test("abbreviations joined by operators are an identity, not prose", () => {
  // A mastery answer ended "…$SST=SSE+SSR$ 和 $F$ 检验的形式完全不变". The
  // single-abbreviation rule did not cover it (operators break its anchor)
  // and `wordsAreMath` rejected each token as a word, so both dollars were
  // escaped and the identity reached the learner as raw source.
  const sentence =
    "自由度统一变成 $n-k-1$（减去 $k$ 个斜率加 $1$ 个截距），$SST=SSE+SSR$ 和 $F$ 检验的形式完全不变。";
  assert.equal(normalizeMathMarkup(sentence), sentence);
  assert.equal(hasInlineMathCandidate("$SST=SSE+SSR$"), true);
  assert.equal(hasMarkdownMath("$SST=SSE+SSR$"), true);

  // The same body in a heading must survive the pass too.
  const heading = "## 六、平方和分解 $SST=SSE+SSR$";
  assert.equal(normalizeMathMarkup(heading), heading);

  for (const input of [
    "$SST=SSE+SSR$",
    "$SST = SSE + SSR$",
    "$GDP=C+I+G+NX$",
    "$SSR=174.8-151.88=22.92$",
    // Abbreviations and one-letter variables can share an identity.
    "$SST/(n-1)=0.148/4=0.037$",
    "$SSR/(n-k-1)=0.027/2=0.0135$",
    "$SSE/k$",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }

  const mixed =
    "于是 $SST/(n-1)=0.148/4=0.037$ 是总变异按每自由度平摊，$SSR/(n-k-1)=0.027/2=0.0135$ 是残差按每自由度平摊。";
  assert.equal(normalizeMathMarkup(mixed), mixed);

  // The 60-character bound is a fallback for word-based bodies, not a
  // property of this structure: the same identity beyond 60 characters is
  // still notation and must render.
  const longIdentity = `$${"SST=SSE+SSR+".repeat(7)}SSR$`;
  assert.ok(longIdentity.length > 61);
  assert.equal(hasInlineMathCandidate(longIdentity), true);
  assert.equal(normalizeMathMarkup(longIdentity), longIdentity);

  // A real lowercase word still makes the body prose, not an identity.
  assert.equal(hasInlineMathCandidate("$SST=the total$"), false);

  // A price line is still currency, not an identity. `or` is a two-letter
  // lowercase connector; the abbreviation tokens must not pull the two
  // dollar signs into one formula. The same holds when the connector and
  // currency words are capitalised.
  const priceLine = "Standard: $5 USD + TAX or $10 USD + TAX.";
  assert.equal(hasInlineMathCandidate(priceLine), false);
  assert.equal(
    normalizeMathMarkup(priceLine),
    "Standard: \\$5 USD + TAX or $10 USD + TAX.",
  );
  const upperPriceLine = "Standard: $5 USD + TAX OR $10 USD + TAX.";
  assert.equal(hasInlineMathCandidate(upperPriceLine), false);
  assert.equal(
    normalizeMathMarkup(upperPriceLine),
    "Standard: \\$5 USD + TAX OR $10 USD + TAX.",
  );

  // Capitalised prose without an operator is still prose.
  assert.equal(hasInlineMathCandidate("$SST AND SSE$"), false);
});

test("a long list of numbers separated by control spaces is maths", () => {
  // A mastery question listed loss values as `$120,\ 145,\ …$`. `\ ` is a
  // control space, not a `\word` command, and the body has no words either, so
  // the length bound was the only thing left to reject it — and it escaped the
  // opening dollar, printing the whole list as raw source.
  const input = String.raw`$120,\ 145,\ 160,\ 178,\ 195,\ 210,\ 228,\ 240,\ 265,\ 290,\ 310,\ 340$`;
  assert.equal(hasInlineMathCandidate(input), true);
  assert.equal(hasMarkdownMath(input), true);
  assert.equal(normalizeMathMarkup(input), input);

  // A long body with prose in it is still prose, not a formula (in any script).
  const prose =
    "$This sentence is long enough to be prose and clearly not a formula$";
  assert.equal(hasInlineMathCandidate(prose), false);
  assert.equal(normalizeMathMarkup(prose), "\\$This sentence is long enough to be prose and clearly not a formula$");

  const cyrillicProse =
    "$50 и ещё очень длинный русский текст без латинских букв до следующего $100";
  assert.equal(hasInlineMathCandidate(cyrillicProse), false);
  assert.equal(
    normalizeMathMarkup(cyrillicProse),
    "\\$50 и ещё очень длинный русский текст без латинских букв до следующего $100",
  );
});

test("an unfinished formula is left alone while streaming", () => {
  assert.equal(normalizeMathMarkup("设 $x^2"), "设 $x^2");
});

// ---------------------------------------------------------------------------
// display fences that were never closed
// ---------------------------------------------------------------------------

test("a display fence cut off mid-formula does not swallow the prose after it", () => {
  // A reply cut at the model's output limit inside `$$…\Big\`; the continuation
  // round starts the next section with no closing fence, so micromark would run
  // one math block over every remaining line. The lesson below it must still
  // render as prose.
  const truncated = [
    "所以",
    "",
    "$$\\{\\tau<\\infty\\}=\\Big\\{\\max_{t\\ge 0}\\big(S(t)-ct\\big)>u\\Big\\### 2（续）把破产改写成「一个随机变量的分布」",
    "",
    "定义最大总损失",
    "",
    "$$L=\\max_{t\\ge 0}\\big(S(t)-ct\\big)\\ \\ge 0 .$$",
    "",
    "破产概率就是 $L$ 的生存函数。",
  ].join("\n");

  const result = normalizeMathMarkup(truncated);

  assert.ok(result.includes("\\$\\$\\{\\tau<\\infty\\}"), result);
  assert.ok(result.includes("$$L=\\max"), result);
  assert.ok(result.includes("破产概率就是 $L$ 的生存函数。"), result);
  assert.equal(normalizeMathMarkup(result), result, "idempotent");
});

test("a fence alone on its line with no closer is escaped", () => {
  const result = normalizeMathMarkup("引入\n\n$$\n\\frac{1}{2}\n\n结尾");
  assert.ok(result.includes("\\$\\$"), result);
  assert.ok(result.includes("结尾"), result);
});

test("a closed display block and a one-line $$ pair are left alone", () => {
  for (const input of [
    "$$\n\\frac{1}{2}\n$$",
    "$$x +\ny\n$$",
    "单行展示 $$x+y$$ 公式",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }
});

// ---------------------------------------------------------------------------
// invariants
// ---------------------------------------------------------------------------

test("normalisation is idempotent", () => {
  for (const input of [
    "反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。",
    "价格 $100 起，另加 $20 运费。",
    "由此可得 \\(x+y\\) 成立。",
    "\\begin{aligned}\na &= b\n\\end{aligned}",
    "反演律 `\\bar{A}` 如上。",
  ]) {
    const once = normalizeMathMarkup(input);
    assert.equal(normalizeMathMarkup(once), once, input);
  }
});

test("routing agrees with what normalisation produces", () => {
  const shouldRender = [
    "反演律 \\overline{A+B}=\\bar{A}\\bar{B} 必须熟练。",
    "反演律 `\\overline{A+B}` 必须熟练。",
    "由此 $ x + y $ 成立。",
    "答案是 \\boxed{42}。",
  ];
  for (const input of shouldRender) {
    assert.equal(hasMarkdownMath(input), true, input);
    assert.notEqual(normalizeMathMarkup(input), input, input);
  }
  // Already-delimited statistics notation must route to KaTeX and survive
  // normalisation byte-for-byte.
  assert.equal(hasMarkdownMath("求 $N$ 的方差 $Var(N)$。"), true);

  const shouldNot = [
    "价格是 $5 和 $10。",
    "把文件放到 C:\\Users\\frank\\Desktop 目录。",
    "运行 `npm run dev` 启动。",
  ];
  for (const input of shouldNot) {
    assert.equal(hasMarkdownMath(input), false, input);
  }
});

test("the routing predicates answer on their own terms", () => {
  assert.equal(hasInlineMathCandidate("设 $x=1$ 成立"), true);
  assert.equal(hasInlineMathCandidate("Tickets cost $5 and $10."), false);
  assert.equal(hasInlineMathCandidate("no dollars here"), false);

  assert.equal(hasBareLatexTrigger("用 \\overline{A} 表示"), true);
  assert.equal(hasBareLatexTrigger("C:\\Users\\frank"), false);
  assert.equal(hasBareLatexTrigger("no backslash"), false);
});

// ---------------------------------------------------------------------------
// inline formulas cut mid-argument
// ---------------------------------------------------------------------------

test("an inline formula cut mid-brace is escaped instead of failing KaTeX", () => {
  // A token-limit cut left `$E(L_1)=\dfrac{`; the continuation repeated the
  // prefix, so the stored line has three dollars, a duplicated lead and an
  // argument-less `\dfrac{`. Escape the orphan dollar; the later complete span
  // must still render.
  const malformed =
    "$E(L_1)=\\dfrac{$E(L_1)=\\dfrac{E(X^2)}{2\\mu}=\\dfrac{200}{2\\times10}=10$";

  const result = normalizeMathMarkup(malformed);

  assert.ok(result.includes("\\$E(L_1)=\\dfrac{"), result);
  assert.ok(
    result.includes(
      "$E(L_1)=\\dfrac{E(X^2)}{2\\mu}=\\dfrac{200}{2\\times10}=10$",
    ),
    result,
  );
  assert.equal(normalizeMathMarkup(result), result, "idempotent");
});

test("a balanced inline fraction is still a formula", () => {
  for (const input of [
    "$E(L_1)=\\dfrac{E(X^2)}{2\\mu}=10$",
    "$\\frac{1}{2}$",
  ]) {
    assert.equal(normalizeMathMarkup(input), input);
  }
});

test("a trailing control space does not escape the closing dollar", () => {
  // `\ ` is a LaTeX control space, often used to leave a blank in a template.
  // Trimming it left `...=\` before the closing `$`, which escaped the
  // delimiter and turned the rest of the line into raw source.
  const input = "$\\psi(0)=\\ $？；$E(N)=\\ $？";
  const result = normalizeMathMarkup(input);

  assert.ok(result.includes("$\\psi(0)=\\ {}$"), result);
  assert.ok(result.includes("$E(N)=\\ {}$"), result);
  assert.equal(normalizeMathMarkup(result), result, "idempotent");
});
