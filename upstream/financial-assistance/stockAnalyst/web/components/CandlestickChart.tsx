import { useEffect, useMemo, useRef } from 'react';

export type Candle = {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

type Props = {
  candles: Candle[];
  height?: number;
};

const downsample = (candles: Candle[], maxBars: number) => {
  if (candles.length <= maxBars) return candles;
  const stride = Math.ceil(candles.length / maxBars);
  const sampled: Candle[] = [];
  for (let i = 0; i < candles.length; i += stride) {
    sampled.push(candles[Math.min(i + stride - 1, candles.length - 1)]);
  }
  return sampled;
};

export function CandlestickChart({ candles, height = 240 }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const series = useMemo(() => {
    const maxBars = 320;
    return downsample(candles, maxBars);
  }, [candles]);

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const resize = () => {
      const width = Math.max(320, Math.floor(container.getBoundingClientRect().width));
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      ctx.clearRect(0, 0, width, height);
      if (!series.length) return;

      const pad = 12;
      const plotW = width - pad * 2;
      const plotH = height - pad * 2;

      let minLow = Number.POSITIVE_INFINITY;
      let maxHigh = Number.NEGATIVE_INFINITY;
      for (const c of series) {
        if (c.low < minLow) minLow = c.low;
        if (c.high > maxHigh) maxHigh = c.high;
      }
      if (!Number.isFinite(minLow) || !Number.isFinite(maxHigh) || maxHigh <= minLow) return;

      const range = maxHigh - minLow;
      const y = (price: number) => pad + ((maxHigh - price) / range) * plotH;

      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, width, height);

      ctx.strokeStyle = '#e5e7eb';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.rect(pad, pad, plotW, plotH);
      ctx.stroke();

      const barStep = plotW / series.length;
      const bodyW = Math.max(1, Math.min(8, Math.floor(barStep * 0.6)));

      for (let i = 0; i < series.length; i += 1) {
        const c = series[i];
        const cx = pad + i * barStep + barStep / 2;
        const openY = y(c.open);
        const closeY = y(c.close);
        const highY = y(c.high);
        const lowY = y(c.low);

        const up = c.close >= c.open;
        ctx.strokeStyle = up ? '#059669' : '#dc2626';
        ctx.fillStyle = up ? '#10b981' : '#ef4444';

        ctx.beginPath();
        ctx.moveTo(cx, highY);
        ctx.lineTo(cx, lowY);
        ctx.stroke();

        const top = Math.min(openY, closeY);
        const bottom = Math.max(openY, closeY);
        const h = Math.max(1, bottom - top);
        ctx.fillRect(cx - bodyW / 2, top, bodyW, h);
      }
    };

    const observer = new ResizeObserver(resize);
    observer.observe(container);
    resize();

    return () => observer.disconnect();
  }, [series, height]);

  return (
    <div ref={containerRef} style={{ width: '100%' }}>
      <canvas ref={canvasRef} />
    </div>
  );
}

