import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import type { EvaluationItem } from "../types/orriven";

export function TelemetryCharts({
  evaluations,
}: {
  evaluations: EvaluationItem[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || evaluations.length === 0) return;

    const styles = getComputedStyle(document.documentElement);
    const borderColor = styles.getPropertyValue("--border-hairline").trim() || "#222732";
    const mutedColor = styles.getPropertyValue("--text-muted").trim() || "#636e7e";
    const panelColor = styles.getPropertyValue("--bg-panel").trim() || "#101318";
    const textColor = styles.getPropertyValue("--text-primary").trim() || "#eceff4";
    const accentColor = styles.getPropertyValue("--accent").trim() || "#e07038";

    const chart = echarts.init(el);
    const labels = evaluations.map((_, i) => `Task ${i + 1}`);
    const scores = evaluations.map((ev) => Math.round(ev.composite_score * 100));
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        backgroundColor: panelColor,
        borderColor,
        textStyle: { color: textColor, fontSize: 12 },
      },
      grid: { top: 28, right: 20, bottom: 24, left: 42 },
      xAxis: {
        type: "category",
        data: labels,
        axisLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: mutedColor, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        splitLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: mutedColor, fontSize: 11 },
      },
      series: [
        {
          name: "Task score (%)",
          type: "line",
          smooth: false,
          symbol: "circle",
          symbolSize: 5,
          lineStyle: { width: 1.5, color: accentColor },
          itemStyle: { color: accentColor },
          data: scores,
        },
      ],
    });

    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [evaluations]);

  if (evaluations.length === 0) {
    return (
      <div className="flex h-full min-h-[160px] items-center justify-center text-[12px] text-[var(--text-muted)]">
        No evaluation scores recorded for this run yet.
      </div>
    );
  }

  return <div ref={containerRef} className="min-h-[150px] w-full flex-1" />;
}
