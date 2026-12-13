"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { sanitizeIframeHtml } from "@/lib/iframe-html";
import {
  getStoredThemePreference,
  resolveTheme,
  subscribeToThemeChanges,
  type Theme,
} from "@/lib/theme";
import type { StageSandboxCommand } from "./types";

function buildWhiteboardThemeBlock(theme?: Theme): string {
  const isDark = theme === "dark" || theme === "glass";
  const defaults = isDark
    ? {
        bg: "#1a1918",
        card: "#242220",
        surface: "#2a2725",
        ink: "#e8e4de",
        muted: "#9b9590",
        border: "#3a3634",
        primary: "#d4734b",
        primaryFg: "#1a1918",
      }
    : {
        bg: "#fdfcf9",
        card: "#ffffff",
        surface: "#f5f2ea",
        ink: "#1c1816",
        muted: "#6d645a",
        border: "#e6decc",
        primary: "#b0501e",
        primaryFg: "#ffffff",
      };

  let tokens = { ...defaults };
  if (typeof window !== "undefined" && typeof document !== "undefined") {
    try {
      const cs = window.getComputedStyle(document.documentElement);
      const pick = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback;
      tokens = {
        bg: pick("--background", defaults.bg),
        card: pick("--card", defaults.card),
        surface: pick("--secondary", defaults.surface),
        ink: pick("--foreground", defaults.ink),
        muted: pick("--muted-foreground", defaults.muted),
        border: pick("--border", defaults.border),
        primary: pick("--primary", defaults.primary),
        primaryFg: pick("--primary-foreground", defaults.primaryFg),
      };
    } catch {
      // Fallback to static editorial palette in headless test environments.
    }
  }

  const vectorPalette = isDark
    ? `--v-coral:#f0997b;--v-coral-fill:rgba(153,60,29,0.28);--v-blue:#85b7eb;--v-blue-fill:rgba(24,95,165,0.28);--v-teal:#5dcaa5;--v-teal-fill:rgba(15,110,86,0.28);--v-amber:#ef9f27;--v-amber-fill:rgba(133,79,11,0.28);--v-purple:#afa9ec;--v-purple-fill:rgba(83,74,183,0.28);--v-green:#97c459;--v-green-fill:rgba(59,109,17,0.28);--v-gray:#b4b2a9;--v-gray-fill:rgba(95,94,90,0.28);--v-axis:#7c7770;--v-grid:rgba(232,228,222,0.10);`
    : `--v-coral:#993c1d;--v-coral-fill:#faece7;--v-blue:#185fa5;--v-blue-fill:#e6f1fb;--v-teal:#0f6e56;--v-teal-fill:#e1f5ee;--v-amber:#854f0b;--v-amber-fill:#faeeda;--v-purple:#534ab7;--v-purple-fill:#eeedfe;--v-green:#3b6d11;--v-green-fill:#eaf3de;--v-gray:#5f5e5a;--v-gray-fill:#f1efe8;--v-axis:#9b9488;--v-grid:rgba(109,100,90,0.14);`;

  return `<meta name="color-scheme" content="${isDark ? "dark" : "light"}">
<style data-dt-wb-theme>
:root{--dt-bg:${tokens.bg};--dt-card:${tokens.card};--dt-surface:${tokens.surface};--dt-ink:${tokens.ink};--dt-muted:${tokens.muted};--dt-border:${tokens.border};--dt-primary:${tokens.primary};--dt-primary-fg:${tokens.primaryFg};--v-ink:var(--dt-ink);--v-muted:var(--dt-muted);${vectorPalette}}
*,*::before,*::after{box-sizing:border-box;}
html,body{width:100%;height:100%;min-height:100vh;margin:0;padding:0;overflow:hidden;background:var(--dt-card);color:var(--dt-ink);font-family:"Geist",ui-sans-serif,-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;font-size:13.5px;line-height:1.5;-webkit-font-smoothing:antialiased;}
var,.wb-math{font-family:"Georgia","Times New Roman",serif;font-style:italic;}
code,output,.wb-num,.wb-val{font-family:"Geist Mono",ui-monospace,SFMono-Regular,Menlo,monospace;font-variant-numeric:tabular-nums;}
.wb-shell{display:flex;flex-direction:column;width:100%;height:100vh;padding:16px 22px;gap:12px;background:var(--dt-card);color:var(--dt-ink);}
.wb-header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 16px;padding-bottom:10px;border-bottom:1px solid var(--dt-border);flex-shrink:0;}
.wb-title-group{display:flex;align-items:center;gap:8px;min-width:0;}
.wb-kicker{font-size:11px;font-weight:600;letter-spacing:0.02em;padding:2px 8px;border-radius:999px;background:var(--dt-surface);border:1px solid var(--dt-border);color:var(--dt-muted);white-space:nowrap;}
.wb-title,h1{margin:0;font-size:15.5px;font-weight:600;letter-spacing:-0.01em;color:var(--dt-ink);}
h2,h3{margin:0;font-size:13.5px;font-weight:600;color:var(--dt-ink);}
.wb-metrics{display:flex;flex-wrap:wrap;align-items:center;gap:8px;}
.wb-chip{display:inline-flex;align-items:baseline;gap:6px;padding:3.5px 11px;border-radius:999px;background:var(--dt-surface);border:1px solid var(--dt-border);font-size:12px;color:var(--dt-muted);font-variant-numeric:tabular-nums;}
.wb-chip strong,.wb-chip b,.wb-chip output{color:var(--dt-ink);font-weight:600;font-family:"Geist Mono",ui-monospace,SFMono-Regular,Menlo,monospace;font-variant-numeric:tabular-nums;}
.wb-canvas{position:relative;flex:1;min-height:0;width:100%;display:flex;align-items:center;justify-content:center;border-radius:16px;background-color:var(--dt-bg);background-image:radial-gradient(var(--v-grid) 1px,transparent 1px);background-size:22px 22px;border:1px solid var(--dt-border);padding:12px 16px;overflow:hidden;color:var(--dt-ink);}
.wb-canvas > div:not(.img-scroll):not(.doc-scroll):not(.sentence){width:100%;height:100%;min-height:0;display:flex;align-items:center;justify-content:center;}
.wb-canvas svg{width:100%;height:100%;max-width:100%;max-height:100%;min-height:200px;display:block;overflow:visible;}
.wb-canvas canvas{max-width:100%;max-height:100%;display:block;}
body:not(:has(.wb-shell)){display:flex;flex-direction:column;height:100vh;padding:14px 20px;gap:10px;}
body:not(:has(.wb-shell)) svg{flex:1;min-height:0;width:100%;max-height:calc(100vh - 120px);}
.wb-dock{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 18px;padding:10px 16px;border-radius:14px;background:var(--dt-surface);border:1px solid var(--dt-border);flex-shrink:0;}
.wb-sliders{display:flex;flex-wrap:wrap;align-items:center;gap:12px 20px;flex:1;min-width:200px;}
.wb-ctrl{display:flex;align-items:center;gap:10px;flex:1;min-width:165px;font-size:12.5px;color:var(--dt-muted);}
.wb-ctrl label{white-space:nowrap;font-weight:500;color:var(--dt-ink);}
.wb-ctrl output,.wb-ctrl .wb-val{min-width:48px;text-align:right;font-weight:600;color:var(--dt-ink);}
.wb-actions{display:flex;align-items:center;gap:8px;}
button{height:32px;padding:0 14px;border-radius:999px;border:1px solid var(--dt-border);background:var(--dt-card);color:var(--dt-ink);font-family:inherit;font-size:12.5px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;transition:background-color 0.15s ease,border-color 0.15s ease,transform 0.12s ease;}
button:hover{background:var(--dt-bg);}
button:active{transform:scale(0.98);}
button.wb-btn-primary,button.primary{background:var(--dt-primary);border-color:var(--dt-primary);color:var(--dt-primary-fg);}
button.wb-btn-primary:hover,button.primary:hover{opacity:0.92;background:var(--dt-primary);}
input[type="range"]{-webkit-appearance:none;appearance:none;flex:1;height:4px;border-radius:999px;background:var(--dt-border);outline:none;cursor:pointer;}
input[type="range"]::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:16px;height:16px;border-radius:50%;background:var(--dt-primary);border:2.5px solid var(--dt-card);box-shadow:0 1px 4px rgba(0,0,0,0.18);transition:transform 0.14s ease;}
input[type="range"]::-webkit-slider-thumb:hover{transform:scale(1.14);}
svg text,svg tspan{font-family:inherit;}
svg text:not([fill]){fill:var(--dt-ink);}
svg .t,svg .th{fill:var(--dt-ink);}
svg .ts{fill:var(--dt-muted);}
.dt-ai-focus{outline:2.5px solid var(--dt-primary) !important;outline-offset:2px !important;box-shadow:0 0 0 6px color-mix(in srgb,var(--dt-primary) 22%,transparent) !important;transition:box-shadow 0.2s ease !important;}
</style>`;
}

const BRIDGE_SCRIPT = `<script>
(function () {
  var queue = [];
  var userHandler = null;
  var stateTimer = null;
  var visualTimer = null;
  var sweepTimer = null;
  var emitTimer = null;
  var strokeTimer = null;
  var canvasDrawing = false;
  var lastVisualPostAt = 0;
  var lastScriptError = "";
  var mountedAt = Date.now();
  var aiOperatingUntil = 0;
  window.addEventListener("error", function (ev) {
    lastScriptError = String((ev && ev.message) || "script_error").slice(0, 140);
  });
  window.stage = window.stage || {};
  window.stage.emit = function (event, payload) {
    scheduleSync("ui_emit", 180);
    var now = Date.now();
    if (now - mountedAt < 1500 || now < aiOperatingUntil) {
      return;
    }
    if (emitTimer) clearTimeout(emitTimer);
    emitTimer = setTimeout(function () {
      emitTimer = null;
      if (Date.now() < aiOperatingUntil) return;
      window.parent.postMessage({ type: "deeptutor:stage:ui-event", event: event, payload: payload || {} }, "*");
    }, 380);
  };
  window.stage.reportState = function (state) {
    window.parent.postMessage({ type: "deeptutor:stage:state", state: state || {} }, "*");
  };
  Object.defineProperty(window.stage, "onHostMessage", {
    configurable: true,
    get: function () { return userHandler; },
    set: function (fn) {
      userHandler = fn;
      while (queue.length && typeof userHandler === "function") {
        userHandler(queue.shift());
      }
    }
  });

  function flashAiTarget(el) {
    if (!el || !el.classList) return;
    el.classList.add("dt-ai-focus");
    setTimeout(function () {
      try { el.classList.remove("dt-ai-focus"); } catch (e) {}
    }, 950);
  }

  function norm(s) {
    return String(s || "").trim().toLowerCase();
  }

  function getControlLabel(el) {
    if (!el) return "";
    if (el.id) {
      var lbl = document.querySelector('label[for="' + el.id.replace(/"/g, "") + '"]');
      if (lbl && lbl.textContent) return lbl.textContent.trim().slice(0, 40);
    }
    var parent = el.closest("label, .control, .ctrl, .row, .slider-row, div");
    if (parent && parent.textContent) {
      return parent.textContent.replace(/\\s+/g, " ").trim().slice(0, 48);
    }
    return el.getAttribute("aria-label") || el.name || el.id || "";
  }

  function findButtonTarget(target) {
    var t = norm(target);
    var btns = Array.prototype.slice.call(document.querySelectorAll('button, [role="button"], input[type="button"]'));
    if (!btns.length) return null;
    if (t) {
      try {
        var direct = document.getElementById(target) || document.querySelector(target);
        if (direct && direct.click) return direct;
      } catch (e) {}
      for (var i = 0; i < btns.length; i += 1) {
        var b = btns[i];
        var hay = norm((b.id || "") + " " + (b.getAttribute("data-action") || "") + " " + (b.getAttribute("aria-label") || "") + " " + (b.textContent || b.value || ""));
        if (hay.indexOf(t) >= 0) return b;
      }
      if (t.indexOf("play") >= 0 || t.indexOf("播放") >= 0 || t.indexOf("演示") >= 0 || t.indexOf("动画") >= 0) {
        for (var j = 0; j < btns.length; j += 1) {
          var bt = norm(btns[j].textContent || btns[j].value || "");
          if (bt.indexOf("▶") >= 0 || bt.indexOf("播放") >= 0 || bt.indexOf("演示") >= 0 || bt.indexOf("动画") >= 0 || bt.indexOf("play") >= 0) {
            return btns[j];
          }
        }
      }
    }
    return btns[0];
  }

  function findInputTarget(target) {
    var t = norm(target);
    var inputs = Array.prototype.slice.call(document.querySelectorAll('input[type="range"], input[type="number"], select, input[type="checkbox"]'));
    if (!inputs.length) return null;
    if (t) {
      try {
        var direct = document.getElementById(target) || document.querySelector(target);
        if (direct && "value" in direct) return direct;
      } catch (e) {}
      for (var i = 0; i < inputs.length; i += 1) {
        var el = inputs[i];
        var hay = norm((el.id || "") + " " + (el.name || "") + " " + getControlLabel(el));
        if (hay.indexOf(t) >= 0) return el;
      }
    }
    var range = document.querySelector('input[type="range"]');
    return range || inputs[0];
  }

  function fireInputValue(el, val) {
    if (!el) return;
    if (el.type === "checkbox") {
      el.checked = Boolean(val);
    } else {
      el.value = String(val);
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function postAutoOverlay(el, label) {
    if (!el || !el.getBoundingClientRect) return;
    var rect = el.getBoundingClientRect();
    var vw = window.innerWidth || document.documentElement.clientWidth || 1;
    var vh = window.innerHeight || document.documentElement.clientHeight || 1;
    if (!rect.width && !rect.height) return;
    var cx = Math.max(8, Math.min(92, ((rect.left + rect.width / 2) / vw) * 100));
    var cy = Math.max(10, Math.min(90, ((rect.top + rect.height / 2) / vh) * 100));
    var wp = Math.max(12, Math.min(82, (rect.width / vw) * 100 + 4));
    var hp = Math.max(12, Math.min(72, (rect.height / vh) * 100 + 6));
    window.parent.postMessage(
      {
        type: "deeptutor:stage:auto-overlay",
        target: { x: Number(cx.toFixed(1)), y: Number(cy.toFixed(1)), width: Number(wp.toFixed(1)), height: Number(hp.toFixed(1)) },
        label: String(label || "")
      },
      "*"
    );
  }

  function findHighlightTarget(target) {
    var t = norm(target);
    if (!t) return document.querySelector("svg, .wb-canvas");
    try {
      var direct = document.getElementById(target) || document.querySelector(target);
      if (direct) return direct;
    } catch (e) {}
    var nodes = Array.prototype.slice.call(
      document.querySelectorAll("svg text, .wb-chip, output, label, button, [data-label], svg g[id]")
    );
    for (var i = 0; i < nodes.length; i += 1) {
      var el = nodes[i];
      var hay = norm((el.id || "") + " " + (el.getAttribute("data-label") || "") + " " + (el.textContent || ""));
      if (hay.indexOf(t) >= 0) return el;
    }
    return document.querySelector("svg, .wb-canvas");
  }

  function executeUniversalOperate(cmd) {
    var op = norm(cmd.operation || "click");
    var target = String(cmd.target || "");
    var callout = String(cmd.prompt || "");
    if (op === "highlight_element") {
      aiOperatingUntil = Date.now() + 500;
      var hl = findHighlightTarget(target);
      if (hl) {
        flashAiTarget(hl);
        postAutoOverlay(hl, callout || target);
        scheduleSync("ai_highlight", 120);
        return true;
      }
      return false;
    }
    if (op === "click") {
      aiOperatingUntil = Date.now() + 650;
      var btn = findButtonTarget(target);
      if (btn) {
        flashAiTarget(btn);
        if (callout) postAutoOverlay(btn, callout);
        btn.click();
        scheduleSync("ai_click", 120);
        return true;
      }
      return false;
    }
    if (op === "set_value") {
      aiOperatingUntil = Date.now() + 750;
      var inp = findInputTarget(target);
      if (inp) {
        var targetVal = cmd.value;
        if (targetVal === undefined || targetVal === null) {
          var mn = Number(inp.min || 0);
          var mx = Number(inp.max || 100);
          var cv = Number(inp.value || mn);
          targetVal = cv < (mn + mx) / 2 ? Number((mn + (mx - mn) * 0.78).toFixed(1)) : Number((mn + (mx - mn) * 0.25).toFixed(1));
        }
        flashAiTarget(inp);
        fireInputValue(inp, targetVal);
        if (callout) postAutoOverlay(inp, callout);
        scheduleSync("ai_set_value", 120);
        return true;
      }
      return false;
    }
    if (op === "sweep_slider") {
      var slider = findInputTarget(target);
      if (!slider) return false;
      if (sweepTimer) { clearInterval(sweepTimer); sweepTimer = null; }
      var args = cmd.args || {};
      var minV = Number(slider.min !== "" ? slider.min : 0);
      var maxV = Number(slider.max !== "" ? slider.max : 60);
      var cur = Number(slider.value !== "" ? slider.value : minV);
      var fromV = args.from_value !== undefined && args.from_value !== null ? Number(args.from_value) : cur;
      var toV = args.to_value !== undefined && args.to_value !== null ? Number(args.to_value) : (cmd.value !== undefined && cmd.value !== null ? Number(cmd.value) : maxV);
      if (Math.abs(toV - fromV) < 0.001 && maxV > minV) {
        var mid = (minV + maxV) / 2;
        toV = cur >= mid ? Number((minV + (maxV - minV) * 0.2).toFixed(2)) : Number((minV + (maxV - minV) * 0.85).toFixed(2));
      }
      var duration = Math.max(400, Math.min(4000, Number(args.duration_ms || 1500)));
      aiOperatingUntil = Date.now() + duration + 500;
      var steps = 15;
      var step = 0;
      flashAiTarget(slider);
      if (callout) postAutoOverlay(document.querySelector("svg") || slider, callout);
      sweepTimer = setInterval(function () {
        step += 1;
        var ratio = Math.min(1, step / steps);
        var nextVal = fromV + (toV - fromV) * ratio;
        fireInputValue(slider, Number(nextVal.toFixed(1)));
        if (step >= steps) {
          clearInterval(sweepTimer);
          sweepTimer = null;
          scheduleSync("ai_sweep_done", 120);
        }
      }, Math.max(30, Math.round(duration / steps)));
      return true;
    }
    return false;
  }

  function autoHealLayout() {
    try {
      var svgs = document.querySelectorAll("svg");
      for (var i = 0; i < svgs.length; i += 1) {
        var s = svgs[i];
        var r = s.getBoundingClientRect();
        if (r.width < 16 || r.height < 16) {
          s.style.width = "100%";
          s.style.height = "100%";
          s.style.minHeight = "220px";
          if (s.parentElement && s.parentElement.tagName === "DIV") {
            s.parentElement.style.width = "100%";
            s.parentElement.style.height = "100%";
          }
        }
      }
    } catch (e) {}
  }

  function collectLiveDom(reason) {
    autoHealLayout();
    var vh = window.innerHeight || document.documentElement.clientHeight || 800;
    var headings = [];
    document.querySelectorAll("h1,h2,h3").forEach(function (h) {
      var txt = (h.textContent || "").replace(/\\s+/g, " ").trim();
      if (txt && headings.length < 4) headings.push(txt.slice(0, 60));
    });
    var controls = [];
    document.querySelectorAll('input[type="range"], input[type="number"], select, input[type="checkbox"]').forEach(function (el) {
      if (controls.length >= 8) return;
      var rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      var visible = !rect || ((rect.width > 0 || rect.height > 0) && rect.top < vh + 8);
      if (!visible) return;
      controls.push({
        id: el.id || el.name || "",
        type: el.type || el.tagName.toLowerCase(),
        label: getControlLabel(el),
        value: el.type === "checkbox" ? el.checked : el.value,
        min: el.min || "",
        max: el.max || ""
      });
    });
    var buttons = [];
    document.querySelectorAll('button, [role="button"]').forEach(function (b) {
      if (buttons.length >= 8) return;
      var rect = b.getBoundingClientRect ? b.getBoundingClientRect() : null;
      var visible = !rect || ((rect.width > 0 || rect.height > 0) && rect.top < vh + 8);
      if (!visible) return;
      var txt = (b.textContent || "").replace(/\\s+/g, " ").trim();
      if (txt) buttons.push({ id: b.id || "", text: txt.slice(0, 40) });
    });
    var svgs = document.querySelectorAll("svg");
    var svgVisible = false;
    for (var sIdx = 0; sIdx < svgs.length; sIdx += 1) {
      var sr = svgs[sIdx].getBoundingClientRect ? svgs[sIdx].getBoundingClientRect() : null;
      if (!sr || (sr.width >= 20 && sr.height >= 20)) { svgVisible = true; break; }
    }
    var canvases = document.querySelectorAll("canvas");
    var imgs = document.querySelectorAll("img");
    var svgShapes = document.querySelectorAll("svg path, svg line, svg circle, svg rect, svg polygon, svg polyline").length;
    var readouts = [];
    document.querySelectorAll("output, [id*='out'], [id*='val'], [id*='read'], .readout, .value, .formula").forEach(function (el) {
      if (readouts.length >= 6) return;
      var txt = (el.textContent || "").replace(/\\s+/g, " ").trim();
      if (txt && txt.length <= 80 && readouts.indexOf(txt) < 0) readouts.push(txt);
    });
    var bodyTextLen = ((document.body && document.body.textContent) || "").replace(/\\s+/g, "").length;
    var visuallyBlank = !(svgVisible && svgShapes > 0) && canvases.length === 0 && imgs.length === 0 && bodyTextLen < 12;
    return {
      mounted: true,
      visually_blank: visuallyBlank,
      script_error: lastScriptError,
      reason: reason || "sync",
      title: document.title || headings[0] || "",
      headings: headings,
      has_svg: svgs.length > 0 && svgVisible,
      has_canvas: canvases.length > 0,
      svg_shape_count: svgShapes,
      controls: controls,
      buttons: buttons,
      readouts: readouts
    };
  }

  function renderFallbackCanvas(domState) {
    try {
      var c = document.createElement("canvas");
      c.width = 768;
      c.height = 480;
      var ctx = c.getContext("2d");
      if (!ctx) return;
      ctx.fillStyle = getComputedStyle(document.body).backgroundColor || "#1A1918";
      ctx.fillRect(0, 0, c.width, c.height);
      var liveCanvas = document.querySelector("canvas");
      if (liveCanvas && liveCanvas.width > 0 && liveCanvas.height > 0) {
        ctx.drawImage(liveCanvas, 24, 56, 720, 360);
      }
      var bodyColor = getComputedStyle(document.body).color || "#E8E4DE";
      ctx.fillStyle = bodyColor;
      ctx.font = "600 18px sans-serif";
      ctx.fillText(domState.title || "中央互动白板", 24, 34);
      var svgEl = document.querySelector("svg");
      if (svgEl && !liveCanvas) {
        try {
          var svgClone = svgEl.cloneNode(true);
          svgClone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
          if (!svgClone.getAttribute("width")) svgClone.setAttribute("width", "720");
          if (!svgClone.getAttribute("height")) svgClone.setAttribute("height", "340");
          var themeStyle = document.querySelector("style[data-dt-wb-theme]");
          if (themeStyle && themeStyle.textContent) {
            var styleNode = document.createElementNS("http://www.w3.org/2000/svg", "style");
            styleNode.textContent = themeStyle.textContent.replace(/:root/g, ":root,svg");
            svgClone.insertBefore(styleNode, svgClone.firstChild);
          }
          var s = new XMLSerializer().serializeToString(svgClone);
          var img = new Image();
          img.onload = function () {
            try {
              ctx.drawImage(img, 24, 52, 720, 340);
              drawFooter(ctx, domState);
              postJpeg(c, domState && domState.reason);
            } catch (e) {}
          };
          img.onerror = function () {
            drawFooter(ctx, domState);
            postJpeg(c, domState && domState.reason);
          };
          img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(s);
          return;
        } catch (e) {}
      }
      drawFooter(ctx, domState);
      postJpeg(c, domState && domState.reason);
    } catch (e) {}
  }

  function drawFooter(ctx, domState) {
    ctx.fillStyle = getComputedStyle(document.body).color || "#9B9590";
    ctx.font = "13px sans-serif";
    var line1 = (domState.controls || []).map(function (ctrl) {
      return (ctrl.label || ctrl.id) + "=" + ctrl.value;
    }).join(" | ");
    if (line1) ctx.fillText(line1.slice(0, 90), 24, 432);
    var line2 = (domState.readouts || []).join(" | ");
    if (line2) ctx.fillText(line2.slice(0, 90), 24, 456);
  }

  function postJpeg(canvas, reason) {
    try {
      if (window.__dtFreeBoardEmpty === true && reason !== "ready") {
        return;
      }
      var now = Date.now();
      if (reason !== "ready" && lastVisualPostAt > 0 && now - lastVisualPostAt < 2400) {
        return;
      }
      var dataUrl = canvas.toDataURL("image/jpeg", 0.68);
      var idx = dataUrl.indexOf(",");
      if (idx >= 0) {
        lastVisualPostAt = now;
        window.parent.postMessage({ type: "deeptutor:stage:visual-frame", data: dataUrl.slice(idx + 1) }, "*");
      }
    } catch (e) {}
  }

  function captureVisualFrame(domState) {
    try {
      var w = Math.max(640, Math.min(1200, document.documentElement.clientWidth || window.innerWidth || 960));
      var h = Math.max(400, Math.min(800, document.documentElement.clientHeight || window.innerHeight || 600));
      var clone = document.documentElement.cloneNode(true);
      clone.querySelectorAll("script").forEach(function (s) { s.remove(); });
      var origInputs = document.querySelectorAll("input, select");
      var cloneInputs = clone.querySelectorAll("input, select");
      for (var i = 0; i < Math.min(origInputs.length, cloneInputs.length); i += 1) {
        if (origInputs[i].type === "checkbox") {
          if (origInputs[i].checked) cloneInputs[i].setAttribute("checked", "checked");
          else cloneInputs[i].removeAttribute("checked");
        } else {
          cloneInputs[i].setAttribute("value", origInputs[i].value);
        }
      }
      var origCanvases = document.querySelectorAll("canvas");
      var cloneCanvases = clone.querySelectorAll("canvas");
      for (var j = 0; j < Math.min(origCanvases.length, cloneCanvases.length); j += 1) {
        try {
          var imgNode = document.createElement("img");
          imgNode.setAttribute("src", origCanvases[j].toDataURL("image/png"));
          imgNode.setAttribute("style", cloneCanvases[j].getAttribute("style") || "width:100%;height:auto;");
          cloneCanvases[j].parentNode && cloneCanvases[j].parentNode.replaceChild(imgNode, cloneCanvases[j]);
        } catch (e) {}
      }
      var xhtml = new XMLSerializer().serializeToString(clone);
      var svgStr = '<svg xmlns="http://www.w3.org/2000/svg" width="' + w + '" height="' + h + '"><foreignObject width="100%" height="100%">' + xhtml + '</foreignObject></svg>';
      var img = new Image();
      img.onload = function () {
        try {
          var scale = Math.min(1, 768 / Math.max(w, h));
          var c = document.createElement("canvas");
          c.width = Math.max(1, Math.round(w * scale));
          c.height = Math.max(1, Math.round(h * scale));
          var ctx = c.getContext("2d");
          if (!ctx) return;
          ctx.fillStyle = getComputedStyle(document.body).backgroundColor || "#FDFCF9";
          ctx.fillRect(0, 0, c.width, c.height);
          ctx.drawImage(img, 0, 0, c.width, c.height);
          postJpeg(c, domState && domState.reason);
        } catch (e) {
          renderFallbackCanvas(domState);
        }
      };
      img.onerror = function () {
        renderFallbackCanvas(domState);
      };
      img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svgStr);
    } catch (e) {
      renderFallbackCanvas(domState);
    }
  }

  function parseRgb(str) {
    if (!str) return null;
    var m = String(str).match(/rgba?\\(\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)(?:\\s*,\\s*(\\d+(?:\\.\\d+)?))?\\s*\\)/i);
    if (!m) return null;
    var a = m[4] !== undefined ? Number(m[4]) : 1;
    if (a < 0.08) return null;
    return [Number(m[1]), Number(m[2]), Number(m[3])];
  }

  function relLum(rgb) {
    var vals = rgb.map(function (v) {
      var c = Math.max(0, Math.min(255, v)) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2];
  }

  function colorSpread(rgb) {
    return Math.max(rgb[0], rgb[1], rgb[2]) - Math.min(rgb[0], rgb[1], rgb[2]);
  }

  function enforceThemeContrast() {
    try {
      var meta = document.querySelector('meta[name="color-scheme"]');
      var isDark = Boolean(meta && String(meta.getAttribute("content") || "").indexOf("dark") >= 0);
      var textNodes = document.querySelectorAll("svg text, svg tspan");
      for (var i = 0; i < textNodes.length; i += 1) {
        var el = textNodes[i];
        var cs = getComputedStyle(el);
        var fillStr = cs && cs.fill ? cs.fill : "";
        if (!fillStr || fillStr === "none" || fillStr === "transparent") continue;
        var rgb = parseRgb(fillStr);
        if (!rgb) continue;
        var lum = relLum(rgb);
        var spread = colorSpread(rgb);
        if (isDark) {
          if (lum < 0.16) {
            el.setAttribute("fill", "var(--dt-ink)");
            el.style.fill = "var(--dt-ink)";
          } else if (lum < 0.34 && spread < 42) {
            el.setAttribute("fill", "var(--dt-muted)");
            el.style.fill = "var(--dt-muted)";
          }
        } else if (lum > 0.86) {
          el.setAttribute("fill", "var(--dt-ink)");
          el.style.fill = "var(--dt-ink)";
        }
      }
      if (isDark) {
        var shapes = document.querySelectorAll("svg line, svg path, svg polyline, svg polygon, svg circle, svg ellipse, svg rect");
        for (var j = 0; j < shapes.length; j += 1) {
          var sh = shapes[j];
          var scs = getComputedStyle(sh);
          var strokeStr = scs && scs.stroke ? scs.stroke : "";
          if (strokeStr && strokeStr !== "none" && strokeStr !== "transparent") {
            var srgb = parseRgb(strokeStr);
            if (srgb && relLum(srgb) < 0.18) {
              sh.setAttribute("stroke", "var(--v-axis)");
              sh.style.stroke = "var(--v-axis)";
            }
          }
          if (sh.tagName && sh.tagName.toLowerCase() === "rect") {
            var w = Number(sh.getAttribute("width") || 0);
            var h = Number(sh.getAttribute("height") || 0);
            var fStr = scs && scs.fill ? scs.fill : "";
            var frgb = parseRgb(fStr);
            if (w >= 260 && h >= 140 && frgb && relLum(frgb) > 0.82) {
              sh.setAttribute("fill", "transparent");
              sh.style.fill = "transparent";
            }
          }
        }
        var htmlNodes = document.querySelectorAll(".wb-canvas p, .wb-canvas span, .wb-canvas div, .wb-canvas label, .wb-header h1, .wb-header span");
        for (var k = 0; k < htmlNodes.length; k += 1) {
          var hn = htmlNodes[k];
          var hcs = getComputedStyle(hn);
          var hrgb = parseRgb(hcs && hcs.color ? hcs.color : "");
          if (hrgb && relLum(hrgb) < 0.22) {
            hn.style.color = "var(--dt-ink)";
          }
        }
      }
    } catch (e) {}
  }

  function scheduleSync(reason, delayMs) {
    if (stateTimer) clearTimeout(stateTimer);
    stateTimer = setTimeout(function () {
      enforceThemeContrast();
      var domState = collectLiveDom(reason);
      window.stage.reportState(domState);
      if (visualTimer) clearTimeout(visualTimer);
      visualTimer = setTimeout(function () {
        captureVisualFrame(domState);
      }, 120);
    }, delayMs || 120);
  }

  window.addEventListener("message", function (ev) {
    if (!ev.data || ev.data.type !== "deeptutor:stage:host-command") return;
    var cmd = ev.data.command || {};
    if (cmd.action === "operate") {
      executeUniversalOperate(cmd);
    }
    if (typeof userHandler === "function") {
      try { userHandler(cmd); } catch (e) {}
      if (cmd.action !== "operate") scheduleSync("host_cmd", 150);
    } else if (cmd.action !== "operate") {
      queue.push(cmd);
    }
  });

  document.addEventListener("input", function () { scheduleSync("user_input", 240); }, true);
  document.addEventListener("change", function (ev) {
    scheduleSync("user_change", 120);
    if (Date.now() < aiOperatingUntil) return;
    var el = ev && ev.target;
    if (!el || !el.tagName) return;
    var tag = el.tagName.toLowerCase();
    var isCtrl = tag === "select" || (tag === "input" && (el.type === "range" || el.type === "number" || el.type === "checkbox"));
    if (!isCtrl) return;
    var domState = collectLiveDom("user_control");
    window.stage.emit("control_changed", {
      control_id: el.id || el.name || "",
      label: getControlLabel(el),
      value: el.type === "checkbox" ? el.checked : el.value,
      readouts: domState.readouts,
      controls: domState.controls
    });
  }, true);
  document.addEventListener("click", function (ev) {
    scheduleSync("user_click", 240);
    if (Date.now() < aiOperatingUntil) return;
    var el = ev && ev.target && ev.target.closest ? ev.target.closest('button, [role="button"]') : null;
    if (!el) return;
    var btnLabel = (el.textContent || el.getAttribute("aria-label") || el.id || "").replace(/\\s+/g, " ").trim().slice(0, 40);
    setTimeout(function () {
      var domState = collectLiveDom("user_button");
      window.stage.emit("button_clicked", {
        control_id: el.id || "",
        label: btnLabel,
        readouts: domState.readouts
      });
    }, 90);
  }, true);
  document.addEventListener("pointerdown", function (ev) {
    var tgt = ev && ev.target;
    if (tgt && tgt.tagName && tgt.tagName.toLowerCase() === "canvas") {
      canvasDrawing = true;
      if (strokeTimer) { clearTimeout(strokeTimer); strokeTimer = null; }
    }
  }, true);
  function onCanvasStrokeUp() {
    if (!canvasDrawing) return;
    canvasDrawing = false;
    if (strokeTimer) clearTimeout(strokeTimer);
    strokeTimer = setTimeout(function () {
      strokeTimer = null;
      scheduleSync("canvas_stroke_pause", 80);
    }, 1100);
  }
  document.addEventListener("pointerup", onCanvasStrokeUp, true);
  document.addEventListener("pointercancel", onCanvasStrokeUp, true);

  function notifyReady() {
    enforceThemeContrast();
    window.parent.postMessage({ type: "deeptutor:stage:ready" }, "*");
    scheduleSync("ready", 160);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", notifyReady);
  } else {
    setTimeout(notifyReady, 0);
  }
})();
</script>`;

export function injectStageBridge(rawHtml: string, theme?: Theme): string {
  if (!rawHtml) return "";
  const sanitized = sanitizeIframeHtml(rawHtml);
  const themeBlock = buildWhiteboardThemeBlock(theme);
  const injected = `${themeBlock}\n${BRIDGE_SCRIPT}`;
  if (/<\/head>/i.test(sanitized)) {
    return sanitized.replace(/<\/head>/i, (match) => `${injected}\n${match}`);
  }
  if (/<head[^>]*>/i.test(sanitized)) {
    return sanitized.replace(/<head[^>]*>/i, (match) => `${match}\n${injected}`);
  }
  return `${injected}\n${sanitized}`;
}

export default function LiveHtmlSandbox({
  html,
  sceneId,
  commands,
  buildingTopic,
  onUiEvent,
  onStageState,
  onVisualFrame,
  onAutoOverlay,
}: {
  html: string;
  sceneId: string;
  commands: StageSandboxCommand[];
  buildingTopic?: string | null;
  onUiEvent: (event: string, payload: Record<string, unknown>) => void;
  onStageState: (state: Record<string, unknown>) => void;
  onVisualFrame?: (b64Jpeg: string) => void;
  onAutoOverlay?: (
    target: { x: number; y: number; width: number; height: number },
    label: string,
  ) => void;
}) {
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const readyRef = useRef(false);
  const sentSeqRef = useRef(0);
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return resolveTheme(getStoredThemePreference());
    } catch {
      return "light";
    }
  });

  useEffect(() => {
    try {
      return subscribeToThemeChanges(setTheme);
    } catch {
      return undefined;
    }
  }, []);

  const srcDoc = useMemo(() => injectStageBridge(html, theme), [html, theme]);

  const flushCommands = useCallbackImpl(iframeRef, readyRef, sentSeqRef, commands);

  useEffect(() => {
    readyRef.current = false;
    sentSeqRef.current = 0;
  }, [srcDoc]);

  useEffect(() => {
    if (!srcDoc) {
      onStageState({
        mounted: false,
        empty: true,
        controls: [],
        buttons: [],
        headings: [],
        readouts: [],
      });
    }
  }, [srcDoc, onStageState]);

  useEffect(() => {
    flushCommands();
  }, [flushCommands]);

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      if (iframeRef.current && ev.source !== iframeRef.current.contentWindow) {
        return;
      }
      const data = ev.data as Record<string, unknown> | null;
      if (!data || typeof data !== "object") return;
      if (data.type === "deeptutor:stage:ready") {
        readyRef.current = true;
        flushCommands();
      } else if (data.type === "deeptutor:stage:ui-event") {
        onUiEvent(
          String(data.event || "interaction"),
          (data.payload as Record<string, unknown>) || {},
        );
      } else if (data.type === "deeptutor:stage:state") {
        onStageState((data.state as Record<string, unknown>) || {});
      } else if (data.type === "deeptutor:stage:visual-frame") {
        const frame = String(data.data || "");
        if (frame) onVisualFrame?.(frame);
      } else if (data.type === "deeptutor:stage:auto-overlay") {
        const tgt = data.target as { x?: number; y?: number; width?: number; height?: number } | undefined;
        if (tgt && typeof tgt.x === "number" && typeof tgt.y === "number") {
          onAutoOverlay?.(
            {
              x: tgt.x,
              y: tgt.y,
              width: typeof tgt.width === "number" ? tgt.width : 24,
              height: typeof tgt.height === "number" ? tgt.height : 18,
            },
            String(data.label || ""),
          );
        }
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [flushCommands, onStageState, onUiEvent, onVisualFrame, onAutoOverlay]);

  if (!srcDoc) {
    if (buildingTopic) {
      return (
        <div
          data-testid="live-sandbox-building"
          className="flex h-full min-h-[320px] w-full flex-1 flex-col gap-3 p-5"
        >
          <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
            <div className="flex items-center gap-2.5">
              <span className="h-2 w-2 animate-ping rounded-full bg-[var(--primary)]" />
              <span className="text-[14px] font-semibold text-[var(--foreground)]">
                正在构建互动白板：{buildingTopic}…
              </span>
            </div>
            <div className="h-6 w-28 animate-pulse rounded-full bg-[var(--secondary)]" />
          </div>
          <div
            className="flex flex-1 items-center justify-center rounded-2xl border border-[var(--border)] bg-[var(--background)]"
            style={{
              backgroundImage: "radial-gradient(var(--border) 1px, transparent 1px)",
              backgroundSize: "22px 22px",
            }}
          >
            <div className="h-36 w-full max-w-[440px] animate-pulse rounded-2xl border border-[var(--border)] bg-[var(--card)]/80 p-5">
              <div className="h-3.5 w-32 rounded-full bg-[var(--secondary)]" />
              <div className="mt-4 h-20 w-full rounded-xl bg-[var(--muted)]/70" />
            </div>
          </div>
          <div className="flex h-12 items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--secondary)] px-4">
            <div className="h-2.5 w-48 animate-pulse rounded-full bg-[var(--border)]" />
            <div className="h-7 w-20 animate-pulse rounded-full bg-[var(--card)]" />
          </div>
        </div>
      );
    }
    return (
      <div
        data-testid="live-sandbox-empty"
        className="flex h-full min-h-[320px] w-full flex-1 items-center justify-center bg-[var(--background)]"
        style={{
          backgroundImage: "radial-gradient(var(--border) 1px, transparent 1px)",
          backgroundSize: "22px 22px",
        }}
      >
        <span className="rounded-full border border-[var(--border)] bg-[var(--card)]/90 px-4 py-1.5 text-[12.5px] font-medium tracking-wide text-[var(--muted-foreground)]">
          互动白板已就绪
        </span>
      </div>
    );
  }

  return (
    <iframe
      ref={iframeRef}
      key={sceneId || "default"}
      title={`Live Co-Control Stage (${sceneId || "default"})`}
      data-testid="live-html-sandbox"
      sandbox="allow-scripts"
      srcDoc={srcDoc}
      className="h-full min-h-[340px] w-full flex-1 border-0 bg-transparent"
    />
  );
}

function useCallbackImpl(
  iframeRef: React.MutableRefObject<HTMLIFrameElement | null>,
  readyRef: React.MutableRefObject<boolean>,
  sentSeqRef: React.MutableRefObject<number>,
  commands: StageSandboxCommand[],
) {
  return () => {
    if (!readyRef.current || !iframeRef.current?.contentWindow) return;
    for (const cmd of commands) {
      if (cmd.seq <= sentSeqRef.current) continue;
      iframeRef.current.contentWindow.postMessage(
        { type: "deeptutor:stage:host-command", command: cmd },
        "*",
      );
      sentSeqRef.current = cmd.seq;
    }
  };
}
