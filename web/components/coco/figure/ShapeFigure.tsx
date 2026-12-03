"use client";

import { useId } from "react";
import { PALETTE } from "../bars/BarsFigure";
import type { FigureItem, FigureLayout, Label } from "./layout";
import { NODE_R } from "./layout";

const FONT = '"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
const HIGHLIGHT = PALETTE.orange;

function FadeIn({ fresh }: { fresh: boolean }) {
  return fresh ? <animate attributeName="opacity" from="0" to="1" dur="0.45s" fill="freeze" /> : null;
}

function LabelText({ label, focus }: { label?: Label; focus: boolean }) {
  if (!label) return null;
  return (
    <text
      x={label.x}
      y={label.y}
      textAnchor={label.anchor}
      dominantBaseline="middle"
      fontSize={17}
      fontWeight={600}
      fill={focus ? HIGHLIGHT : PALETTE.ink}
      paintOrder="stroke"
      stroke={PALETTE.paper}
      strokeWidth={4}
    >
      {label.text}
    </text>
  );
}

function Item({ item, marker }: { item: FigureItem; marker: string }) {
  const stroke = item.focus ? HIGHLIGHT : PALETTE.ink;
  const width = item.focus ? 3.5 : 2;
  let body: React.ReactNode;
  switch (item.type) {
    case "grid":
      body = item.lines.map(([a, b], i) => (
        <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={PALETTE.cell} strokeWidth={1.2} />
      ));
      break;
    case "polygon":
      body = (
        <path
          d={item.d}
          fill={item.shade || item.focus ? (item.focus ? PALETTE.band : PALETTE.cell) : "none"}
          fillOpacity={0.7}
          stroke={stroke}
          strokeWidth={width}
          strokeLinejoin="round"
        />
      );
      break;
    case "circle":
      body = (
        <circle
          cx={item.c.x}
          cy={item.c.y}
          r={item.r}
          fill="none"
          stroke={item.focus ? HIGHLIGHT : PALETTE.blue}
          strokeWidth={width}
          strokeDasharray={item.dashed ? "6 5" : undefined}
        />
      );
      break;
    case "segment":
      body = (
        <>
          <line
            x1={item.a.x}
            y1={item.a.y}
            x2={item.b.x}
            y2={item.b.y}
            stroke={stroke}
            strokeWidth={width}
            strokeLinecap="round"
            strokeDasharray={item.dashed ? "6 5" : undefined}
            markerEnd={item.arrow ? `url(#${marker})` : undefined}
          />
          {item.ticks && <path d={item.ticks} stroke={stroke} strokeWidth={2} />}
        </>
      );
      break;
    case "angle":
      body = <path d={item.d} fill="none" stroke={item.focus ? HIGHLIGHT : PALETTE.green} strokeWidth={2.2} />;
      break;
    case "point":
      body = item.node ? (
        <>
          <circle
            cx={item.p.x}
            cy={item.p.y}
            r={NODE_R}
            fill={item.focus ? PALETTE.band : "#FFFFFF"}
            stroke={stroke}
            strokeWidth={width}
          />
          <text
            x={item.p.x}
            y={item.p.y}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={17}
            fontWeight={600}
            fill={PALETTE.ink}
          >
            {item.node}
          </text>
        </>
      ) : (
        <circle cx={item.p.x} cy={item.p.y} r={item.focus ? 5 : 3.5} fill={stroke} />
      );
      break;
    case "text":
      body = (
        <text x={item.p.x} y={item.p.y} textAnchor="middle" dominantBaseline="middle" fontSize={16} fill={item.focus ? HIGHLIGHT : PALETTE.blue}>
          {item.text}
        </text>
      );
      break;
  }
  return (
    <g data-testid={`fig-${item.id}`} data-focus={item.focus || undefined}>
      <FadeIn fresh={item.fresh} />
      {body}
      <LabelText label={item.label} focus={item.focus} />
    </g>
  );
}

export default function ShapeFigure({ layout, title }: { layout: FigureLayout; title: string }) {
  const marker = `coco-fig-arrow-${useId().replace(/:/g, "")}`;
  return (
    <svg
      viewBox={`0 0 ${layout.width} ${layout.height}`}
      role="img"
      aria-label={title}
      style={{ width: "100%", maxHeight: 460, height: "auto", background: PALETTE.paper, borderRadius: 12, fontFamily: FONT }}
    >
      <defs>
        <marker id={marker} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill={PALETTE.ink} />
        </marker>
      </defs>
      {layout.items.map((item) => (
        <Item key={item.id} item={item} marker={marker} />
      ))}
    </svg>
  );
}
