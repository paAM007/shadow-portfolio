// ECharts, tree-shaken to what the app uses, with resize handling and an accessible label.
import { useEffect, useRef } from "react";
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import {
  DataZoomComponent,
  GridComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import { C } from "../lib/theme";

echarts.use([LineChart, ScatterChart, BarChart, GridComponent, TooltipComponent, MarkLineComponent, DataZoomComponent, SVGRenderer]);

export const FONT = '"Instrument Sans Variable", "Instrument Sans", system-ui, sans-serif';
export const MONO = FONT;
// Getters, so a spread (...AXIS) or a read (AXIS.axisLabel) picks up the current theme's colours.
export const AXIS = {
  get axisLine() { return { lineStyle: { color: C.line } }; },
  get axisTick() { return { show: false }; },
  get axisLabel() { return { color: C.muted, fontSize: 12, fontFamily: MONO }; },
  get splitLine() { return { lineStyle: { color: C.grid } }; },
};
export const TOOLTIP = {
  trigger: "axis" as const,
  get backgroundColor() { return C.panel; },
  get borderColor() { return C.line; },
  get textStyle() { return { color: C.ink, fontFamily: FONT, fontSize: 12 }; },
  extraCssText: "box-shadow:0 10px 30px rgba(20,33,61,.18);border-radius:6px;padding:10px 12px;font-variant-numeric:tabular-nums;",
};

interface Props {
  option: EChartsCoreOption;
  height: number;
  label: string;
  onClick?: (params: { data?: unknown; dataIndex?: number; seriesIndex?: number }) => void;
}

export function EChart({ option, height, label, onClick }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const click = useRef(onClick);
  click.current = onClick;

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, undefined, { renderer: "svg" });
    chart.current = c;
    c.on("click", (p) => click.current?.(p as never));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption({ textStyle: { fontFamily: FONT }, backgroundColor: "transparent", animationDuration: 300, ...option }, { notMerge: true });
  }, [option]);

  return <div ref={el} role="img" aria-label={label} style={{ width: "100%", height }} />;
}
