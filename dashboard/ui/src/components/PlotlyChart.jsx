import React, { useEffect, useRef } from 'react';

export default function PlotlyChart({ data, layout, config, className }) {
  const chartRef = useRef(null);

  useEffect(() => {
    let mounted = true;
    let plotly;

    const render = async () => {
      if (!chartRef.current) return;
      const mod = await import('plotly.js-dist-min');
      plotly = mod.default || mod;
      if (!mounted || !plotly || !chartRef.current) return;

      await plotly.newPlot(
        chartRef.current,
        data || [],
        {
          autosize: true,
          margin: { l: 40, r: 20, t: 30, b: 40 },
          ...layout,
        },
        {
          responsive: true,
          displaylogo: false,
          ...config,
        }
      );
    };

    render();

    return () => {
      mounted = false;
      if (plotly && chartRef.current) {
        plotly.purge(chartRef.current);
      }
    };
  }, [data, layout, config]);

  return <div ref={chartRef} className={className} />;
}
