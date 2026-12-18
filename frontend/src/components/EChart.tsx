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

echarts.use([LineChart, ScatterChart, BarChart, GridComponent, TooltipComponent, MarkLineComponent, DataZoomComponent, SVGRenderer]);

export const FONT = '"Geist Variable", Geist, system-ui, sans-serif';
export const AXIS = {
  axisLine: { lineStyle: { color: "#C3CAD6" } },
  axisTick: { show: false },
  axisLabel: { color: "#5A6478", fontSize: 12, fontFamily: FONT },
  splitLine: { lineStyle: { color: "#EEF1F5" } },
};
export const TOOLTIP = {
  trigger: "axis" as const,
  backgroundColor: "#fff",
  borderColor: "#DFE3EA",
  textStyle: { color: "#0F1729", fontFamily: FONT, fontSize: 12 },
  extraCssText: "box-shadow:0 4px 16px rgba(15,23,41,.12);border-radius:8px;padding:10px 12px;",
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
    chart.current?.setOption({ textStyle: { fontFamily: FONT }, animationDuration: 300, ...option }, { notMerge: true });
  }, [option]);

  return <div ref={el} role="img" aria-label={label} style={{ width: "100%", height }} />;
}
