"use client";

import dynamic from "next/dynamic";

/** Loaded after the page: no route should pay for it up front. */
export const InlineCalculator = dynamic(
  () => import("./InlineCalculator").then((module) => module.InlineCalculator),
  { ssr: false },
);
