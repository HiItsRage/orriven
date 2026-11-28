import * as echarts from "echarts";
import { useEffect, useMemo, useRef } from "react";
import type { ThemeMode } from "../types/orriven";
import { extractSimulationMetricSeries } from "./SimulationWorld";
import type { SimulationEventLike } from "./types";

const CHART_COLORS = [
  "#2ec4b6",
  "#e07038",
  "#34d399",
  "#f59e0b",
  "#818cf8",
  "#fb7185",
];

export interface SimulationMetricsChartProps {
  events: SimulationEventLike[];
  themeMode: ThemeMode;
}

export function SimulationMetricsChart({
  events,
  themeMode,
}: SimulationMetricsChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const seriesData = useMemo(
    () => extractSimulationMetricSeries(events),
    [events]
  );

  useEffect(() => {
    const el = containerRef.current;
    if (!el || seriesData.ticks.length === 0) return;

    const chart = echarts.init(el);
    const isLight = themeMode === "light";
    const axisLabelColor = isLight ? "#525866" : "#8c96a8";
    const splitLineColor = isLight
      ? "rgba(0,0,0,0.08)"
      : "rgba(255,255,255,0.06)";

    chart.setOption({
      animation: false,
      tooltip: {
        trigger: "axis",
        backgroundColor: isLight ? "#ffffff" : "#141822",
        borderColor: isLight ? "#d0d5dd" : "#252b3b",
        textStyle: {
          color: isLight ? "#101828" : "#f0f2f5",
          fontSize: 11,
        },
      },
      legend: {
        top: 0,
        textStyle: { color: axisLabelColor, fontSize: 10 },
      },
      grid: { top: 28, left: 40, right: 16, bottom: 22 },
      xAxis: {
        type: "category",
        data: seriesData.ticks,
        axisLabel: { color: axisLabelColor, fontSize: 10 },
        axisLine: { lineStyle: { color: splitLineColor } },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: axisLabelColor, fontSize: 10 },
        splitLine: { lineStyle: { color: splitLineColor } },
      },
      series: seriesData.series.map((s, idx) => ({
        name: s.name,
        type: "line",
        smooth: true,
        showSymbol: seriesData.ticks.length <= 24,
        symbolSize: 4,
        data: s.data,
        lineStyle: {
          width: 2,
          color: CHART_COLORS[idx % CHART_COLORS.length],
        },
        itemStyle: {
          color: CHART_COLORS[idx % CHART_COLORS.length],
        },
      })),
    });

    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(el);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [seriesData, themeMode]);

  if (seriesData.ticks.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-[11px] text-[var(--text-muted)]">
        Step the simulation to record time-series metrics.
      </div>
    );
  }

  return <div ref={containerRef} className="h-full w-full min-h-[150px]" />;
}
