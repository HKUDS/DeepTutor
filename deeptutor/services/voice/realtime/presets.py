"""Verified, zero-ambiguity interactive whiteboard presets for realtime teaching."""

from __future__ import annotations

import re

_SLOPE_SANDBOX_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">函数图像</span>
      <h1 class="wb-title">一次函数斜率变化实验</h1>
    </div>
    <div class="wb-metrics">
      <span class="wb-chip"><var>y</var> = <strong id="formula-k">1.0</strong><var>x</var></span>
    </div>
  </header>
  <main class="wb-canvas">
    <svg viewBox="-140 -90 280 180" width="560" height="360" id="coord-svg" aria-label="函数坐标系">
      <g stroke="var(--v-grid, rgba(109,100,90,0.14))" stroke-width="0.7">
        <line x1="-120" y1="-60" x2="120" y2="-60" />
        <line x1="-120" y1="-30" x2="120" y2="-30" />
        <line x1="-120" y1="30" x2="120" y2="30" />
        <line x1="-120" y1="60" x2="120" y2="60" />
        <line x1="-90" y1="-75" x2="-90" y2="75" />
        <line x1="-60" y1="-75" x2="-60" y2="75" />
        <line x1="-30" y1="-75" x2="-30" y2="75" />
        <line x1="30" y1="-75" x2="30" y2="75" />
        <line x1="60" y1="-75" x2="60" y2="75" />
        <line x1="90" y1="-75" x2="90" y2="75" />
      </g>
      <line x1="-126" y1="0" x2="126" y2="0" stroke="var(--v-axis, #9b9488)" stroke-width="1" />
      <line x1="0" y1="-82" x2="0" y2="82" stroke="var(--v-axis, #9b9488)" stroke-width="1" />
      <polygon points="126,-2.5 131,0 126,2.5" fill="var(--v-axis, #9b9488)" />
      <polygon points="-2.5,-82 0,-87 2.5,-82" fill="var(--v-axis, #9b9488)" />
      <text x="126" y="10" font-size="7" fill="var(--v-gray, #5f5e5a)" font-style="italic">x</text>
      <text x="6" y="-80" font-size="7" fill="var(--v-gray, #5f5e5a)" font-style="italic">y</text>
      <line id="main-line" x1="-75" y1="75" x2="75" y2="-75" stroke="var(--v-blue, #185fa5)" stroke-width="2.2" stroke-linecap="round" />
      <circle id="intercept-dot" cx="0" cy="0" r="3.6" fill="var(--v-coral, #993c1d)" stroke="var(--dt-card, #ffffff)" stroke-width="1.4" />
    </svg>
  </main>
  <footer class="wb-dock">
    <div class="wb-sliders">
      <div class="wb-ctrl">
        <label for="slope-slider">斜率 <var>k</var></label>
        <input id="slope-slider" type="range" min="-3" max="3" step="0.1" value="1" aria-label="斜率滑块 k" />
        <output id="slope-val">1.0</output>
      </div>
    </div>
  </footer>
</div>
<script>
(function() {
  const state = { k: 1.0, b: 0.0 };
  const slider = document.getElementById("slope-slider");
  const slopeVal = document.getElementById("slope-val");
  const formulaK = document.getElementById("formula-k");
  const line = document.getElementById("main-line");
  const dot = document.getElementById("intercept-dot");

  function clipLine(k, b) {
    const X = 120, Y = 75;
    const pts = [];
    const yAtNegX = k * (-X) + b * 20;
    if (Math.abs(yAtNegX) <= Y) pts.push([-X, yAtNegX]);
    const yAtPosX = k * X + b * 20;
    if (Math.abs(yAtPosX) <= Y) pts.push([X, yAtPosX]);
    if (Math.abs(k) > 1e-6) {
      const xAtNegY = (-Y - b * 20) / k;
      if (Math.abs(xAtNegY) < X) pts.push([xAtNegY, -Y]);
      const xAtPosY = (Y - b * 20) / k;
      if (Math.abs(xAtPosY) < X) pts.push([xAtPosY, Y]);
    }
    if (pts.length < 2) return [-X, 0, X, 0];
    pts.sort((a, b) => a[0] - b[0]);
    const p1 = pts[0], p2 = pts[pts.length - 1];
    return [p1[0], -p1[1], p2[0], -p2[1]];
  }

  function redraw() {
    const k = Number(state.k);
    const b = Number(state.b);
    const textK = k.toFixed(1);
    slopeVal.textContent = textK;
    formulaK.textContent = textK;
    slider.value = String(k);
    const [x1, y1, x2, y2] = clipLine(k, b);
    line.setAttribute("x1", x1.toFixed(2));
    line.setAttribute("y1", y1.toFixed(2));
    line.setAttribute("x2", x2.toFixed(2));
    line.setAttribute("y2", y2.toFixed(2));
    dot.setAttribute("cy", String(-b * 20));
    window.stage && window.stage.reportState({ scene_id: "slope_lab", params: { k, b } });
  }

  slider.addEventListener("input", () => {
    state.k = Number(slider.value);
    redraw();
  });
  slider.addEventListener("change", () => {
    window.stage && window.stage.emit("slider_changed", { k: state.k, b: state.b });
  });

  function animateSlopeTo(targetK) {
    const startK = Number(state.k);
    if (Math.abs(targetK - startK) < 0.05) {
      state.k = targetK;
      redraw();
      return;
    }
    const startTs = performance.now();
    const duration = 260;
    function step(now) {
      const t = Math.min(1, (now - startTs) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      state.k = startK + (targetK - startK) * eased;
      redraw();
      if (t < 1) {
        requestAnimationFrame(step);
      } else {
        state.k = targetK;
        redraw();
      }
    }
    requestAnimationFrame(step);
  }

  window.stage = window.stage || {};
  window.stage.onHostMessage = function(msg) {
    if (!msg || !msg.action) return;
    if (msg.action === "patch" && msg.patch && msg.patch.params) {
      Object.assign(state, msg.patch.params);
      redraw();
    } else if (msg.action === "call" && msg.method === "setSlope") {
      const targetK = Number((msg.args && msg.args.k) ?? state.k);
      animateSlopeTo(targetK);
    }
  };
  redraw();
})();
</script>
</body>
</html>"""

_CLOZE_SANDBOX_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  .sentence { max-width: 660px; font-size: 22px; line-height: 2.1; font-weight: 400; color: var(--dt-ink, #1c1816); text-align: center; }
  .blank { height: auto; padding: 3px 14px; margin: 0 4px; background: var(--v-coral-fill, #faece7); border-color: var(--v-coral, #993c1d); color: var(--v-coral, #993c1d); font-size: 14.5px; }
  .blank.revealed { background: transparent; border-color: transparent; color: var(--dt-primary, #b0501e); font-size: 22px; font-weight: 600; padding: 0 4px; }
</style>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">语境背诵</span>
      <h1 class="wb-title">核心词汇填空练习</h1>
    </div>
    <span class="wb-chip">点击空白胶囊或直接口述揭晓</span>
  </header>
  <main class="wb-canvas">
    <div class="sentence" id="sentence-box">
      To <button type="button" class="blank" id="blank-1" data-word="mitigate">缓解</button> the impact of rapid change, we should
      <button type="button" class="blank" id="blank-2" data-word="articulate">清晰表达</button> our reasoning step by step.
    </div>
  </main>
</div>
<script>
(function() {
  document.querySelectorAll(".blank").forEach((btn) => {
    btn.addEventListener("click", () => {
      const word = btn.getAttribute("data-word");
      btn.textContent = word;
      btn.classList.add("revealed");
      window.stage && window.stage.emit("blank_revealed", { id: btn.id, word });
    });
  });
  window.stage = window.stage || {};
  window.stage.onHostMessage = function(msg) {
    if (!msg || !msg.action) return;
    if (msg.action === "call" && msg.method === "revealBlank") {
      const target = document.getElementById(msg.args && msg.args.id);
      if (target) {
        target.textContent = target.getAttribute("data-word");
        target.classList.add("revealed");
      }
    }
  };
})();
</script>
</body>
</html>"""

_PHYSICS_FORCE_KEYWORDS_RE = re.compile(
    r"(物理|力学|受力|斜面|倾角|重力|分力|合力|分解|摩擦|支持力|弹力|牛顿|平行四边形|滑块|物块)",
    re.IGNORECASE,
)
_VECTOR_TIE_KEYWORDS_RE = re.compile(
    r"(领带|晾衣绳|悬挂|吊绳|两根绳|绳子夹角|共点力平衡)",
    re.IGNORECASE,
)
_MATH_FUNC_FAMILY_RE = re.compile(
    r"(函数家族|几种函数|四类函数|基本初等函数|指数函数|对数函数|复合函数|对勾函数|函数叠加)",
    re.IGNORECASE,
)
_LINEAR_SLOPE_KEYWORDS_RE = re.compile(
    r"(一次函数|斜率|截距|y\s*=\s*kx|直线方程)",
    re.IGNORECASE,
)

PHYSICS_INCLINED_PLANE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<title>斜面受力分析与重力正交分解</title>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">物理必修一</span>
      <h1 class="wb-title">斜面受力分析与重力正交分解</h1>
    </div>
    <div class="wb-metrics">
      <span class="wb-chip"><var>G</var> = <output id="out-g">50.0 N</output></span>
      <span class="wb-chip"><var>G</var>₁ = <var>mg</var>·sin<var>θ</var> = <output id="out-g1">25.0 N</output></span>
      <span class="wb-chip"><var>G</var>₂ = <var>F</var><sub>N</sub> = <var>mg</var>·cos<var>θ</var> = <output id="out-g2">43.3 N</output></span>
    </div>
  </header>
  <main class="wb-canvas">
    <svg id="stage-svg" viewBox="0 0 720 400" width="720" height="400" xmlns="http://www.w3.org/2000/svg" aria-label="斜面受力分析互动实验">
      <defs>
        <marker id="arr-coral" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-coral)" />
        </marker>
        <marker id="arr-blue" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-blue)" />
        </marker>
        <marker id="arr-amber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-amber)" />
        </marker>
        <marker id="arr-teal" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-teal)" />
        </marker>
        <marker id="arr-purple" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-purple)" />
        </marker>
      </defs>
      <line x1="64" y1="336" x2="656" y2="336" stroke="var(--v-axis)" stroke-width="2" stroke-linecap="round" />
      <polygon id="wedge-poly" points="116,336 480,126 480,336" fill="var(--v-gray-fill)" stroke="var(--v-axis)" stroke-width="2" stroke-linejoin="round" />
      <path id="theta-arc" d="" fill="none" stroke="var(--v-amber)" stroke-width="2" />
      <text id="theta-label" x="176" y="324" font-size="13.5" font-weight="600" fill="var(--v-amber)">θ = 30°</text>

      <g id="block-group">
        <rect id="block-rect" x="-34" y="-21" width="68" height="42" rx="6" fill="var(--v-blue-fill)" stroke="var(--v-blue)" stroke-width="2" />
      </g>

      <g id="decomp-group">
        <line id="proj-1" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-axis)" stroke-width="1.5" stroke-dasharray="5 4" />
        <line id="proj-2" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-axis)" stroke-width="1.5" stroke-dasharray="5 4" />
        <line id="vec-g1" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-teal)" stroke-width="2.6" stroke-linecap="round" marker-end="url(#arr-teal)" />
        <line id="vec-g2" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-purple)" stroke-width="2.6" stroke-linecap="round" marker-end="url(#arr-purple)" />
        <text id="lbl-g1" x="0" y="0" font-size="13.5" font-weight="600" fill="var(--v-teal)">G₁=mg·sinθ</text>
        <text id="lbl-g2" x="0" y="0" font-size="13.5" font-weight="600" fill="var(--v-purple)">G₂=mg·cosθ</text>
      </g>

      <line id="vec-fn" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-blue)" stroke-width="2.8" stroke-linecap="round" marker-end="url(#arr-blue)" />
      <line id="vec-f" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-amber)" stroke-width="2.8" stroke-linecap="round" marker-end="url(#arr-amber)" />
      <line id="vec-g" x1="0" y1="0" x2="0" y2="0" stroke="var(--v-coral)" stroke-width="3" stroke-linecap="round" marker-end="url(#arr-coral)" />
      <circle id="cm-dot" cx="0" cy="0" r="4.2" fill="var(--dt-ink)" />

      <text id="lbl-g" x="0" y="0" font-size="14" font-weight="600" fill="var(--v-coral)">G = mg</text>
      <text id="lbl-fn" x="0" y="0" font-size="13.5" font-weight="600" fill="var(--v-blue)">F_N 支持力</text>
      <text id="lbl-f" x="0" y="0" font-size="13.5" font-weight="600" fill="var(--v-amber)">f 静摩擦力</text>
    </svg>
  </main>
  <footer class="wb-dock">
    <div class="wb-sliders">
      <div class="wb-ctrl">
        <label for="angle-slider">倾角 <var>θ</var></label>
        <input id="angle-slider" name="theta" type="range" min="10" max="60" step="1" value="30" aria-label="斜面倾角 θ" />
        <output id="angle-val">30°</output>
      </div>
      <div class="wb-ctrl">
        <label for="mass-slider">质量 <var>m</var></label>
        <input id="mass-slider" name="mass" type="range" min="2" max="10" step="1" value="5" aria-label="物块质量 m" />
        <output id="mass-val">5 kg</output>
      </div>
    </div>
    <div class="wb-actions">
      <button type="button" id="toggle-decomp">正交分解线：开</button>
      <button type="button" id="play-btn" class="wb-btn-primary">▶ 动态扫角演示</button>
      <button type="button" id="reset-btn">↺ 复位</button>
    </div>
  </footer>
</div>
<script>
(function () {
  var state = { theta: 30, mass: 5, showDecomp: true };
  var animId = 0;
  var angleSlider = document.getElementById("angle-slider");
  var massSlider = document.getElementById("mass-slider");
  var angleVal = document.getElementById("angle-val");
  var massVal = document.getElementById("mass-val");
  var outG = document.getElementById("out-g");
  var outG1 = document.getElementById("out-g1");
  var outG2 = document.getElementById("out-g2");
  var toggleBtn = document.getElementById("toggle-decomp");
  var playBtn = document.getElementById("play-btn");
  var resetBtn = document.getElementById("reset-btn");

  function setLine(id, x1, y1, x2, y2) {
    var el = document.getElementById(id);
    el.setAttribute("x1", x1.toFixed(1));
    el.setAttribute("y1", y1.toFixed(1));
    el.setAttribute("x2", x2.toFixed(1));
    el.setAttribute("y2", y2.toFixed(1));
  }

  function setPos(id, x, y) {
    var el = document.getElementById(id);
    el.setAttribute("x", x.toFixed(1));
    el.setAttribute("y", y.toFixed(1));
  }

  function redraw() {
    var deg = Number(state.theta);
    var m = Number(state.mass);
    var rad = (deg * Math.PI) / 180;
    var cosT = Math.cos(rad);
    var sinT = Math.sin(rad);

    angleSlider.value = String(Math.round(deg));
    massSlider.value = String(m);
    angleVal.textContent = Math.round(deg) + "°";
    massVal.textContent = m + " kg";

    var G = m * 10;
    var G1 = G * sinT;
    var G2 = G * cosT;
    outG.textContent = G.toFixed(1) + " N";
    outG1.textContent = G1.toFixed(1) + " N";
    outG2.textContent = G2.toFixed(1) + " N";

    var ax = 116, ay = 336;
    var L = Math.min(430, 255 / Math.max(0.32, sinT));
    var RampL = Math.max(320, Math.min(440, L));
    var bx = ax + RampL * cosT;
    var by = ay - RampL * sinT;
    document.getElementById("wedge-poly").setAttribute(
      "points",
      ax.toFixed(1) + "," + ay.toFixed(1) + " " + bx.toFixed(1) + "," + by.toFixed(1) + " " + bx.toFixed(1) + "," + ay.toFixed(1)
    );

    var rArc = 52;
    var arcX = ax + rArc * cosT;
    var arcY = ay - rArc * sinT;
    document.getElementById("theta-arc").setAttribute(
      "d",
      "M " + (ax + rArc).toFixed(1) + " " + ay.toFixed(1) + " A " + rArc + " " + rArc + " 0 0 0 " + arcX.toFixed(1) + " " + arcY.toFixed(1)
    );
    var midRad = rad / 2;
    var lblTheta = document.getElementById("theta-label");
    lblTheta.setAttribute("x", (ax + 68 * Math.cos(midRad)).toFixed(1));
    lblTheta.setAttribute("y", (ay - 68 * Math.sin(midRad) + 5).toFixed(1));
    lblTheta.textContent = "θ = " + Math.round(deg) + "°";

    var s = RampL * 0.54;
    var px = ax + s * cosT;
    var py = ay - s * sinT;
    var uxUp = cosT, uyUp = -sinT;
    var nxUp = -sinT, nyUp = -cosT;
    var ox = px + 21 * nxUp;
    var oy = py + 21 * nyUp;

    document.getElementById("block-group").setAttribute(
      "transform",
      "translate(" + ox.toFixed(1) + "," + oy.toFixed(1) + ") rotate(" + (-deg).toFixed(1) + ")"
    );
    var cm = document.getElementById("cm-dot");
    cm.setAttribute("cx", ox.toFixed(1));
    cm.setAttribute("cy", oy.toFixed(1));

    var scale = 1.45 + m * 0.08;
    var lenG = Math.min(142, Math.max(76, G * scale));
    var lenG1 = lenG * sinT;
    var lenG2 = lenG * cosT;

    var gx = ox, gy = oy + lenG;
    var fnx = ox + lenG2 * nxUp, fny = oy + lenG2 * nyUp;
    var fx = ox + lenG1 * uxUp, fy = oy + lenG1 * uyUp;
    var g1x = ox - lenG1 * uxUp, g1y = oy - lenG1 * uyUp;
    var g2x = ox - lenG2 * nxUp, g2y = oy - lenG2 * nyUp;

    setLine("vec-g", ox, oy, gx, gy);
    setLine("vec-fn", ox, oy, fnx, fny);
    setLine("vec-f", ox, oy, fx, fy);
    setLine("vec-g1", ox, oy, g1x, g1y);
    setLine("vec-g2", ox, oy, g2x, g2y);
    setLine("proj-1", g1x, g1y, gx, gy);
    setLine("proj-2", g2x, g2y, gx, gy);

    setPos("lbl-g", gx + 10, gy + 4);
    setPos("lbl-fn", fnx - 68, fny - 8);
    setPos("lbl-f", fx + 10, fy - 6);
    setPos("lbl-g1", g1x - 96, g1y + 16);
    setPos("lbl-g2", g2x + 12, g2y + 12);

    document.getElementById("decomp-group").style.display = state.showDecomp ? "inline" : "none";
    toggleBtn.textContent = state.showDecomp ? "正交分解线：开" : "正交分解线：关";
  }

  angleSlider.addEventListener("input", function () {
    state.theta = Number(angleSlider.value);
    redraw();
  });
  angleSlider.addEventListener("change", function () {
    window.stage && window.stage.emit("angle_changed", { theta: state.theta, mass: state.mass });
  });
  massSlider.addEventListener("input", function () {
    state.mass = Number(massSlider.value);
    redraw();
  });
  massSlider.addEventListener("change", function () {
    window.stage && window.stage.emit("mass_changed", { theta: state.theta, mass: state.mass });
  });
  toggleBtn.addEventListener("click", function () {
    state.showDecomp = !state.showDecomp;
    redraw();
    window.stage && window.stage.emit("toggle_decomposition", { showDecomp: state.showDecomp });
  });
  resetBtn.addEventListener("click", function () {
    if (animId) { cancelAnimationFrame(animId); animId = 0; }
    state.theta = 30;
    state.mass = 5;
    state.showDecomp = true;
    redraw();
  });
  playBtn.addEventListener("click", function () {
    if (animId) { cancelAnimationFrame(animId); animId = 0; }
    var startTs = performance.now();
    var dur = 2200;
    function tick(now) {
      var p = Math.min(1, (now - startTs) / dur);
      var eased = 0.5 - 0.5 * Math.cos(Math.PI * p);
      state.theta = 15 + 40 * eased;
      redraw();
      if (p < 1) {
        animId = requestAnimationFrame(tick);
      } else {
        animId = 0;
      }
    }
    animId = requestAnimationFrame(tick);
  });

  window.stage = window.stage || {};
  window.stage.onHostMessage = function (msg) {
    if (!msg) return;
    if (msg.action === "patch" && msg.patch && msg.patch.params) {
      if (msg.patch.params.theta !== undefined) state.theta = Number(msg.patch.params.theta);
      if (msg.patch.params.mass !== undefined) state.mass = Number(msg.patch.params.mass);
      redraw();
    }
  };
  redraw();
})();
</script>
</body>
</html>"""

PHYSICS_VECTOR_TIE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<title>共点力平衡与悬挂（领带）模型</title>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">物理必修一</span>
      <h1 class="wb-title">共点力悬挂（晾衣绳 / 领带）分解模型</h1>
    </div>
    <div class="wb-metrics">
      <span class="wb-chip">重物 <var>G</var> = <output id="out-g">60 N</output></span>
      <span class="wb-chip">两绳夹角 2<var>α</var> = <output id="out-2a">60°</output></span>
      <span class="wb-chip">单绳拉力 <var>F</var>₁ = <var>F</var>₂ = <output id="out-f">34.6 N</output></span>
    </div>
  </header>
  <main class="wb-canvas">
    <svg id="stage-svg" viewBox="0 0 720 400" width="720" height="400" xmlns="http://www.w3.org/2000/svg" aria-label="悬挂共点力平衡模型">
      <defs>
        <marker id="tie-blue" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-blue)" />
        </marker>
        <marker id="tie-coral" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-coral)" />
        </marker>
        <marker id="tie-teal" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M1,1.5 L8.5,5 L1,8.5 Z" fill="var(--v-teal)" />
        </marker>
      </defs>
      <rect x="90" y="34" width="540" height="12" rx="4" fill="var(--v-gray-fill)" stroke="var(--v-axis)" stroke-width="1.5" />
      <line id="rope-left" x1="220" y1="46" x2="360" y2="205" stroke="var(--v-axis)" stroke-width="2" />
      <line id="rope-right" x1="500" y1="46" x2="360" y2="205" stroke="var(--v-axis)" stroke-width="2" />

      <line id="para-left" x1="360" y1="95" x2="290" y2="140" stroke="var(--v-axis)" stroke-width="1.5" stroke-dasharray="5 4" />
      <line id="para-right" x1="360" y1="95" x2="430" y2="140" stroke="var(--v-axis)" stroke-width="1.5" stroke-dasharray="5 4" />

      <line id="vec-f1" x1="360" y1="205" x2="290" y2="140" stroke="var(--v-blue)" stroke-width="3" stroke-linecap="round" marker-end="url(#tie-blue)" />
      <line id="vec-f2" x1="360" y1="205" x2="430" y2="140" stroke="var(--v-blue)" stroke-width="3" stroke-linecap="round" marker-end="url(#tie-blue)" />
      <line id="vec-fsum" x1="360" y1="205" x2="360" y2="105" stroke="var(--v-teal)" stroke-width="2.8" stroke-linecap="round" marker-end="url(#tie-teal)" />
      <line id="vec-g" x1="360" y1="205" x2="360" y2="305" stroke="var(--v-coral)" stroke-width="3" stroke-linecap="round" marker-end="url(#tie-coral)" />

      <line x1="360" y1="205" x2="360" y2="245" stroke="var(--v-axis)" stroke-width="2" />
      <rect x="328" y="245" width="64" height="44" rx="8" fill="var(--v-coral-fill)" stroke="var(--v-coral)" stroke-width="2" />
      <text x="360" y="272" text-anchor="middle" font-size="13.5" font-weight="600" fill="var(--v-coral)">重物 m</text>
      <circle cx="360" cy="205" r="5" fill="var(--dt-ink)" />

      <text id="lbl-f1" x="250" y="138" font-size="13.5" font-weight="600" fill="var(--v-blue)">F₁</text>
      <text id="lbl-f2" x="444" y="138" font-size="13.5" font-weight="600" fill="var(--v-blue)">F₂</text>
      <text id="lbl-fsum" x="372" y="102" font-size="13.5" font-weight="600" fill="var(--v-teal)">F_合 = G</text>
      <text id="lbl-g" x="374" y="324" font-size="13.5" font-weight="600" fill="var(--v-coral)">G (竖直向下)</text>
    </svg>
  </main>
  <footer class="wb-dock">
    <div class="wb-sliders">
      <div class="wb-ctrl">
        <label for="spread-slider">两绳夹角 2<var>α</var></label>
        <input id="spread-slider" type="range" min="30" max="150" step="2" value="60" aria-label="两绳夹角 2α" />
        <output id="spread-val">60°</output>
      </div>
      <div class="wb-ctrl">
        <label for="weight-slider">重力 <var>G</var></label>
        <input id="weight-slider" type="range" min="30" max="100" step="5" value="60" aria-label="重力 G" />
        <output id="weight-val">60 N</output>
      </div>
    </div>
    <div class="wb-actions">
      <button type="button" id="play-btn" class="wb-btn-primary">▶ 演示张角拉平</button>
      <button type="button" id="reset-btn">↺ 复位</button>
    </div>
  </footer>
</div>
<script>
(function () {
  var state = { spread: 60, weight: 60 };
  var animId = 0;
  var spreadSlider = document.getElementById("spread-slider");
  var weightSlider = document.getElementById("weight-slider");

  function setLine(id, x1, y1, x2, y2) {
    var el = document.getElementById(id);
    el.setAttribute("x1", x1.toFixed(1));
    el.setAttribute("y1", y1.toFixed(1));
    el.setAttribute("x2", x2.toFixed(1));
    el.setAttribute("y2", y2.toFixed(1));
  }

  function redraw() {
    var spread = Number(state.spread);
    var G = Number(state.weight);
    var alpha = ((spread / 2) * Math.PI) / 180;
    var cosA = Math.cos(alpha);
    var sinA = Math.sin(alpha);
    var F = G / (2 * cosA);

    spreadSlider.value = String(Math.round(spread));
    weightSlider.value = String(G);
    document.getElementById("spread-val").textContent = Math.round(spread) + "°";
    document.getElementById("weight-val").textContent = G + " N";
    document.getElementById("out-g").textContent = G + " N";
    document.getElementById("out-2a").textContent = Math.round(spread) + "°";
    document.getElementById("out-f").textContent = F.toFixed(1) + " N";

    var kx = 360, ky = 210, ceilY = 46;
    var dx = Math.min(255, (ky - ceilY) * Math.tan(alpha));
    var anchorY = ceilY;
    if ((ky - ceilY) * Math.tan(alpha) > 255) {
      anchorY = ky - 255 / Math.tan(alpha);
    }
    setLine("rope-left", kx - dx, anchorY, kx, ky);
    setLine("rope-right", kx + dx, anchorY, kx, ky);

    var scale = 1.25;
    var lenG = G * scale;
    var lenF = Math.min(220, F * scale);
    var f1x = kx - lenF * sinA, f1y = ky - lenF * cosA;
    var f2x = kx + lenF * sinA, f2y = ky - lenF * cosA;
    var sumY = ky - 2 * lenF * cosA;

    setLine("vec-f1", kx, ky, f1x, f1y);
    setLine("vec-f2", kx, ky, f2x, f2y);
    setLine("vec-fsum", kx, ky, kx, sumY);
    setLine("vec-g", kx, ky, kx, ky + lenG);
    setLine("para-left", f1x, f1y, kx, sumY);
    setLine("para-right", f2x, f2y, kx, sumY);

    var lf1 = document.getElementById("lbl-f1");
    lf1.setAttribute("x", (f1x - 46).toFixed(1));
    lf1.setAttribute("y", (f1y + 4).toFixed(1));
    lf1.textContent = "F₁=" + F.toFixed(0) + "N";

    var lf2 = document.getElementById("lbl-f2");
    lf2.setAttribute("x", (f2x + 10).toFixed(1));
    lf2.setAttribute("y", (f2y + 4).toFixed(1));
    lf2.textContent = "F₂=" + F.toFixed(0) + "N";

    document.getElementById("lbl-fsum").setAttribute("y", Math.max(66, sumY + 4).toFixed(1));
    document.getElementById("lbl-g").setAttribute("y", Math.min(374, ky + lenG + 14).toFixed(1));
  }

  spreadSlider.addEventListener("input", function () {
    state.spread = Number(spreadSlider.value);
    redraw();
  });
  spreadSlider.addEventListener("change", function () {
    window.stage && window.stage.emit("spread_changed", { spread_deg: state.spread, weight: state.weight });
  });
  weightSlider.addEventListener("input", function () {
    state.weight = Number(weightSlider.value);
    redraw();
  });
  weightSlider.addEventListener("change", function () {
    window.stage && window.stage.emit("weight_changed", { spread_deg: state.spread, weight: state.weight });
  });
  document.getElementById("reset-btn").addEventListener("click", function () {
    if (animId) { cancelAnimationFrame(animId); animId = 0; }
    state.spread = 60;
    state.weight = 60;
    redraw();
  });
  document.getElementById("play-btn").addEventListener("click", function () {
    if (animId) { cancelAnimationFrame(animId); animId = 0; }
    var startTs = performance.now();
    function tick(now) {
      var p = Math.min(1, (now - startTs) / 2200);
      state.spread = 36 + 108 * (0.5 - 0.5 * Math.cos(Math.PI * p));
      redraw();
      if (p < 1) animId = requestAnimationFrame(tick);
      else animId = 0;
    }
    animId = requestAnimationFrame(tick);
  });
  redraw();
})();
</script>
</body>
</html>"""

MATH_FUNCTION_FAMILY_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<title>高一数学必修一函数家族与复合函数</title>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">数学必修一</span>
      <h1 class="wb-title" id="board-title">基本初等函数家族与复合函数拆解</h1>
    </div>
    <div class="wb-metrics">
      <span class="wb-chip">参数 <var>a</var> = <output id="out-a">2.0</output></span>
      <span class="wb-chip" id="readout-chip"><output id="out-eval">x₀=1.5 → u=g(x₀)=2.25 → y=f(u)=3.25</output></span>
    </div>
  </header>
  <main class="wb-canvas">
    <svg id="stage-svg" viewBox="0 0 720 400" width="720" height="400" xmlns="http://www.w3.org/2000/svg" aria-label="必修一函数图像互动坐标系">
      <g stroke="var(--v-grid)" stroke-width="1">
        <line x1="60" y1="80" x2="660" y2="80" /><line x1="60" y1="140" x2="660" y2="140" />
        <line x1="60" y1="260" x2="660" y2="260" /><line x1="60" y1="320" x2="660" y2="320" />
        <line x1="180" y1="36" x2="180" y2="364" /><line x1="270" y1="36" x2="270" y2="364" />
        <line x1="450" y1="36" x2="450" y2="364" /><line x1="540" y1="36" x2="540" y2="364" />
      </g>
      <line x1="60" y1="200" x2="664" y2="200" stroke="var(--v-axis)" stroke-width="1.8" />
      <line x1="360" y1="364" x2="360" y2="32" stroke="var(--v-axis)" stroke-width="1.8" />
      <polygon points="664,196 673,200 664,204" fill="var(--v-axis)" />
      <polygon points="356,32 360,23 364,32" fill="var(--v-axis)" />
      <text x="660" y="218" font-size="13" font-style="italic" fill="var(--dt-muted)">x</text>
      <text x="370" y="36" font-size="13" font-style="italic" fill="var(--dt-muted)">y</text>
      <text x="346" y="216" font-size="12" fill="var(--dt-muted)">O</text>

      <path id="curve-1" d="" fill="none" stroke="var(--v-blue)" stroke-width="2.5" stroke-linecap="round" />
      <path id="curve-2" d="" fill="none" stroke="var(--v-coral)" stroke-width="2.5" stroke-linecap="round" />
      <path id="curve-3" d="" fill="none" stroke="var(--v-teal)" stroke-width="2.5" stroke-linecap="round" />
      <path id="curve-4" d="" fill="none" stroke="var(--v-purple)" stroke-width="2.5" stroke-linecap="round" />

      <circle id="trace-dot" cx="420" cy="140" r="5" fill="var(--v-coral)" />
      <text id="lbl-c1" x="530" y="92" font-size="13.5" font-weight="600" fill="var(--v-blue)">一次函数 y = x</text>
      <text id="lbl-c2" x="470" y="58" font-size="13.5" font-weight="600" fill="var(--v-coral)">二次函数 y = 0.5a·x²</text>
      <text id="lbl-c3" x="372" y="76" font-size="13.5" font-weight="600" fill="var(--v-teal)">指数函数 y = aˣ</text>
      <text id="lbl-c4" x="526" y="152" font-size="13.5" font-weight="600" fill="var(--v-purple)">对数函数 y = logₐx</text>
    </svg>
  </main>
  <footer class="wb-dock">
    <div class="wb-sliders">
      <div class="wb-ctrl">
        <label for="param-a">参数 <var>a</var></label>
        <input id="param-a" type="range" min="1.4" max="3.0" step="0.1" value="2.0" aria-label="函数底数或系数 a" />
        <output id="param-a-val">2.0</output>
      </div>
      <div class="wb-ctrl">
        <label for="param-x">取点 <var>x</var>₀</label>
        <input id="param-x" type="range" min="0.4" max="3.2" step="0.1" value="1.5" aria-label="自变量取点 x0" />
        <output id="param-x-val">1.5</output>
      </div>
    </div>
    <div class="wb-actions">
      <button type="button" id="mode-family" class="wb-btn-primary">四类初等函数</button>
      <button type="button" id="mode-comp">对勾叠加与复合</button>
    </div>
  </footer>
</div>
<script>
(function () {
  var state = { a: 2.0, x0: 1.5, mode: "family" };
  var ox = 360, oy = 200, sx = 60, sy = 44;
  var sliderA = document.getElementById("param-a");
  var sliderX = document.getElementById("param-x");
  var btnFamily = document.getElementById("mode-family");
  var btnComp = document.getElementById("mode-comp");

  function buildPath(fn, xMin, xMax, step) {
    var d = "";
    var penDown = false;
    for (var x = xMin; x <= xMax; x += step) {
      var y = fn(x);
      if (!isFinite(y) || Math.abs(y) > 4.2) {
        penDown = false;
        continue;
      }
      var px = ox + x * sx;
      var py = oy - y * sy;
      if (px < 56 || px > 664 || py < 28 || py > 372) {
        penDown = false;
        continue;
      }
      d += (penDown ? " L " : "M ") + px.toFixed(1) + " " + py.toFixed(1);
      penDown = true;
    }
    return d;
  }

  function redraw() {
    var a = Number(state.a);
    var x0 = Number(state.x0);
    sliderA.value = a.toFixed(1);
    sliderX.value = x0.toFixed(1);
    document.getElementById("param-a-val").textContent = a.toFixed(1);
    document.getElementById("param-x-val").textContent = x0.toFixed(1);
    document.getElementById("out-a").textContent = a.toFixed(1);

    var dot = document.getElementById("trace-dot");
    if (state.mode === "family") {
      btnFamily.className = "wb-btn-primary";
      btnComp.className = "";
      document.getElementById("curve-1").setAttribute("d", buildPath(function (x) { return x; }, -4.5, 4.5, 0.1));
      document.getElementById("curve-2").setAttribute("d", buildPath(function (x) { return 0.45 * a * x * x - 1.2; }, -3.8, 3.8, 0.06));
      document.getElementById("curve-3").setAttribute("d", buildPath(function (x) { return Math.pow(a, x); }, -4.2, 2.6, 0.06));
      document.getElementById("curve-4").setAttribute("d", buildPath(function (x) { return Math.log(x) / Math.log(a); }, 0.08, 4.6, 0.05));
      document.getElementById("lbl-c1").textContent = "1. 一次函数 y = x";
      document.getElementById("lbl-c2").textContent = "2. 二次函数 y = " + (0.45 * a).toFixed(1) + "x² - 1.2";
      document.getElementById("lbl-c3").textContent = "3. 指数函数 y = " + a.toFixed(1) + "ˣ";
      document.getElementById("lbl-c4").textContent = "4. 对数函数 y = log_" + a.toFixed(1) + "(x)";
      var yExp = Math.pow(a, x0);
      dot.setAttribute("cx", (ox + x0 * sx).toFixed(1));
      dot.setAttribute("cy", Math.max(32, Math.min(368, oy - yExp * sy)).toFixed(1));
      document.getElementById("out-eval").textContent = "x₀=" + x0.toFixed(1) + " → aˣ=" + yExp.toFixed(2) + "，logₐx=" + (Math.log(x0) / Math.log(a)).toFixed(2);
    } else {
      btnFamily.className = "";
      btnComp.className = "wb-btn-primary";
      document.getElementById("curve-1").setAttribute("d", buildPath(function (x) { return x; }, -4.5, 4.5, 0.1));
      document.getElementById("curve-2").setAttribute("d", buildPath(function (x) { return Math.abs(x) < 0.18 ? NaN : a / x; }, -4.5, 4.5, 0.04));
      document.getElementById("curve-3").setAttribute("d", buildPath(function (x) { return Math.abs(x) < 0.18 ? NaN : x + a / x; }, -4.5, 4.5, 0.04));
      document.getElementById("curve-4").setAttribute("d", buildPath(function (x) { return Math.sqrt(Math.max(0, x * x - 0.5 * a)); }, -4.5, 4.5, 0.05));
      document.getElementById("lbl-c1").textContent = "内层1: y₁ = x";
      document.getElementById("lbl-c2").textContent = "内层2: y₂ = a/x";
      document.getElementById("lbl-c3").textContent = "叠加对勾: y = x + a/x (极值 x=√a)";
      document.getElementById("lbl-c4").textContent = "复合函数: y = √(x² - 0.5a)";
      var yHook = x0 + a / x0;
      dot.setAttribute("cx", (ox + x0 * sx).toFixed(1));
      dot.setAttribute("cy", Math.max(32, Math.min(368, oy - yHook * sy)).toFixed(1));
      document.getElementById("out-eval").textContent = "x₀=" + x0.toFixed(1) + " → x₀+a/x₀=" + yHook.toFixed(2) + " (均值不等式拐点 √a=" + Math.sqrt(a).toFixed(2) + ")";
    }
  }

  sliderA.addEventListener("input", function () { state.a = Number(sliderA.value); redraw(); });
  sliderA.addEventListener("change", function () { window.stage && window.stage.emit("param_a_changed", { a: state.a, mode: state.mode }); });
  sliderX.addEventListener("input", function () { state.x0 = Number(sliderX.value); redraw(); });
  sliderX.addEventListener("change", function () { window.stage && window.stage.emit("param_x_changed", { x0: state.x0, mode: state.mode }); });
  btnFamily.addEventListener("click", function () { state.mode = "family"; redraw(); window.stage && window.stage.emit("mode_switched", { mode: "family" }); });
  btnComp.addEventListener("click", function () { state.mode = "composite"; redraw(); window.stage && window.stage.emit("mode_switched", { mode: "composite" }); });
  redraw();
})();
</script>
</body>
</html>"""

FREE_WHITEBOARD_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<title>自由白板</title>
<style>
  #free-canvas { width: 100%; height: 100%; display: block; touch-action: none; cursor: crosshair; border-radius: 12px; }
  .wb-colors { display: flex; align-items: center; gap: 6px; }
  .swatch { width: 22px; height: 22px; padding: 0; border-radius: 999px; border: 2px solid var(--dt-border); }
  .swatch.active { outline: 2px solid var(--dt-primary); outline-offset: 2px; }
</style>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">随堂草稿</span>
      <h1 class="wb-title">自由白板</h1>
    </div>
    <div class="wb-metrics">
      <span class="wb-chip">可直接手写画草稿，开口提问即自动切换实验台</span>
    </div>
  </header>
  <main class="wb-canvas" id="canvas-host" style="padding:0;">
    <canvas id="free-canvas" aria-label="自由手写白板"></canvas>
  </main>
  <footer class="wb-dock">
    <div class="wb-colors" role="group" aria-label="画笔颜色">
      <button type="button" class="swatch active" data-var="--dt-ink" title="主墨色" style="background:var(--dt-ink)"></button>
      <button type="button" class="swatch" data-var="--v-coral" title="珊瑚红" style="background:var(--v-coral)"></button>
      <button type="button" class="swatch" data-var="--v-blue" title="海蓝" style="background:var(--v-blue)"></button>
      <button type="button" class="swatch" data-var="--v-teal" title="青绿" style="background:var(--v-teal)"></button>
    </div>
    <div class="wb-actions">
      <button type="button" id="pen-btn" class="wb-btn-primary">画笔</button>
      <button type="button" id="eraser-btn">橡皮</button>
      <button type="button" id="undo-btn">撤销</button>
      <button type="button" id="clear-btn">清空</button>
      <button type="button" id="grid-btn">网格：开</button>
    </div>
  </footer>
</div>
<script>
(function () {
  var host = document.getElementById("canvas-host");
  var canvas = document.getElementById("free-canvas");
  var ctx = canvas.getContext("2d");
  var penBtn = document.getElementById("pen-btn");
  var eraserBtn = document.getElementById("eraser-btn");
  var undoBtn = document.getElementById("undo-btn");
  var clearBtn = document.getElementById("clear-btn");
  var gridBtn = document.getElementById("grid-btn");
  var swatches = Array.prototype.slice.call(document.querySelectorAll(".swatch"));

  var strokes = [];
  var current = null;
  var tool = "pen";
  var colorVar = "--dt-ink";
  var showGrid = true;
  var dpr = Math.max(1, window.devicePixelRatio || 1);

  function cssVar(name, fallback) {
    var val = getComputedStyle(document.documentElement).getPropertyValue(name);
    return (val && val.trim()) || fallback;
  }

  function resize() {
    var rect = host.getBoundingClientRect();
    var w = Math.max(320, Math.floor(rect.width || 720));
    var h = Math.max(220, Math.floor(rect.height || 380));
    dpr = Math.max(1, window.devicePixelRatio || 1);
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    redraw();
  }

  function redraw() {
    if (!ctx) return;
    var w = canvas.width / dpr;
    var h = canvas.height / dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    if (showGrid) {
      var gridColor = cssVar("--v-grid", "rgba(109,100,90,0.14)");
      ctx.strokeStyle = gridColor;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (var gx = 28; gx < w; gx += 28) {
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, h);
      }
      for (var gy = 28; gy < h; gy += 28) {
        ctx.moveTo(0, gy);
        ctx.lineTo(w, gy);
      }
      ctx.stroke();
    }

    for (var i = 0; i < strokes.length; i += 1) {
      var st = strokes[i];
      if (!st.pts.length) continue;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      if (st.tool === "eraser") {
        ctx.globalCompositeOperation = "destination-out";
        ctx.lineWidth = 18;
      } else {
        ctx.globalCompositeOperation = "source-over";
        ctx.strokeStyle = cssVar(st.colorVar, "#1c1816");
        ctx.lineWidth = 2.6;
      }
      ctx.beginPath();
      ctx.moveTo(st.pts[0][0], st.pts[0][1]);
      for (var j = 1; j < st.pts.length; j += 1) {
        ctx.lineTo(st.pts[j][0], st.pts[j][1]);
      }
      if (st.pts.length === 1) {
        ctx.lineTo(st.pts[0][0] + 0.1, st.pts[0][1] + 0.1);
      }
      ctx.stroke();
      ctx.restore();
    }
    window.__dtFreeBoardEmpty = strokes.length === 0;
  }

  function pointOf(ev) {
    var r = canvas.getBoundingClientRect();
    return [ev.clientX - r.left, ev.clientY - r.top];
  }

  canvas.addEventListener("pointerdown", function (ev) {
    if (ev.button !== 0 && ev.pointerType === "mouse") return;
    try { canvas.setPointerCapture(ev.pointerId); } catch (e) {}
    current = { tool: tool, colorVar: colorVar, pts: [pointOf(ev)] };
    strokes.push(current);
    redraw();
  });
  canvas.addEventListener("pointermove", function (ev) {
    if (!current) return;
    current.pts.push(pointOf(ev));
    redraw();
  });
  function endStroke() { current = null; }
  canvas.addEventListener("pointerup", endStroke);
  canvas.addEventListener("pointercancel", endStroke);

  function syncToolButtons() {
    penBtn.className = tool === "pen" ? "wb-btn-primary" : "";
    eraserBtn.className = tool === "eraser" ? "wb-btn-primary" : "";
    gridBtn.textContent = showGrid ? "网格：开" : "网格：关";
  }

  penBtn.addEventListener("click", function () { tool = "pen"; syncToolButtons(); });
  eraserBtn.addEventListener("click", function () { tool = "eraser"; syncToolButtons(); });
  undoBtn.addEventListener("click", function () { strokes.pop(); redraw(); });
  clearBtn.addEventListener("click", function () { strokes = []; redraw(); });
  gridBtn.addEventListener("click", function () { showGrid = !showGrid; syncToolButtons(); redraw(); });
  swatches.forEach(function (btn) {
    btn.addEventListener("click", function () {
      colorVar = btn.getAttribute("data-var") || "--dt-ink";
      tool = "pen";
      swatches.forEach(function (b) { b.classList.toggle("active", b === btn); });
      syncToolButtons();
    });
  });

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(resize).observe(host);
  } else {
    window.addEventListener("resize", resize);
  }
  syncToolButtons();
  resize();
})();
</script>
</body>
</html>"""

PRESET_SCENES: dict[str, tuple[str, str, list[str]]] = {
    "free_board": (
        "free_board",
        FREE_WHITEBOARD_HTML,
        ["pen-btn", "eraser-btn", "undo-btn", "clear-btn", "grid-btn"],
    ),
    "physics_inclined_plane": (
        "physics_inclined_plane",
        PHYSICS_INCLINED_PLANE_HTML,
        ["angle-slider", "mass-slider", "toggle-decomp", "play-btn"],
    ),
    "inclined_plane": (
        "physics_inclined_plane",
        PHYSICS_INCLINED_PLANE_HTML,
        ["angle-slider", "mass-slider", "toggle-decomp", "play-btn"],
    ),
    "physics_vector_tie": (
        "physics_vector_tie",
        PHYSICS_VECTOR_TIE_HTML,
        ["spread-slider", "weight-slider", "play-btn"],
    ),
    "vector_tie": (
        "physics_vector_tie",
        PHYSICS_VECTOR_TIE_HTML,
        ["spread-slider", "weight-slider", "play-btn"],
    ),
    "math_function_family": (
        "math_function_family",
        MATH_FUNCTION_FAMILY_HTML,
        ["param-a", "param-x", "mode-family", "mode-comp"],
    ),
    "function_family": (
        "math_function_family",
        MATH_FUNCTION_FAMILY_HTML,
        ["param-a", "param-x", "mode-family", "mode-comp"],
    ),
    "math_linear_slope": (
        "slope_lab",
        _SLOPE_SANDBOX_HTML,
        ["slope-slider"],
    ),
    "slope_lab": (
        "slope_lab",
        _SLOPE_SANDBOX_HTML,
        ["slope-slider"],
    ),
    "slope": (
        "slope_lab",
        _SLOPE_SANDBOX_HTML,
        ["slope-slider"],
    ),
    "english_cloze_stage": (
        "cloze_stage",
        _CLOZE_SANDBOX_HTML,
        ["blank-1", "blank-2"],
    ),
    "cloze_stage": (
        "cloze_stage",
        _CLOZE_SANDBOX_HTML,
        ["blank-1", "blank-2"],
    ),
    "cloze_drill": (
        "cloze_stage",
        _CLOZE_SANDBOX_HTML,
        ["blank-1", "blank-2"],
    ),
    "cloze": (
        "cloze_stage",
        _CLOZE_SANDBOX_HTML,
        ["blank-1", "blank-2"],
    ),
}


def resolve_preset_scene(
    preferred_scene: str,
    *,
    topic: str = "",
    learner_question: str = "",
) -> tuple[str, str, list[str]] | None:
    """Resolve unambiguous preset scene while preventing ``slope_lab`` from hijacking physics."""
    key = str(preferred_scene or "").strip().lower()
    combined = f"{topic} {learner_question}".strip()

    # Guard #1: Never allow ``slope`` / ``slope_lab`` to mount math y=kx when topic is physics!
    if key in {"slope", "slope_lab", "math_linear_slope"} and combined:
        if _VECTOR_TIE_KEYWORDS_RE.search(combined):
            return PRESET_SCENES["physics_vector_tie"]
        if _PHYSICS_FORCE_KEYWORDS_RE.search(combined) and not _LINEAR_SLOPE_KEYWORDS_RE.search(
            combined
        ):
            return PRESET_SCENES["physics_inclined_plane"]

    if key in PRESET_SCENES:
        return PRESET_SCENES[key]

    if key == "custom":
        return None

    # Guard #2: Auto-match verified high-precision interactive labs for core textbook topics
    if combined:
        if _VECTOR_TIE_KEYWORDS_RE.search(combined):
            return PRESET_SCENES["physics_vector_tie"]
        if (
            "斜面" in combined or "受力分析" in combined or "重力分解" in combined
        ) and _PHYSICS_FORCE_KEYWORDS_RE.search(combined):
            return PRESET_SCENES["physics_inclined_plane"]
        if _MATH_FUNC_FAMILY_RE.search(combined):
            return PRESET_SCENES["math_function_family"]

    return None


__all__ = [
    "FREE_WHITEBOARD_HTML",
    "MATH_FUNCTION_FAMILY_HTML",
    "PHYSICS_INCLINED_PLANE_HTML",
    "PHYSICS_VECTOR_TIE_HTML",
    "PRESET_SCENES",
    "_CLOZE_SANDBOX_HTML",
    "_SLOPE_SANDBOX_HTML",
    "resolve_preset_scene",
]
