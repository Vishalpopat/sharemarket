import { useEffect, useRef } from 'react'
import {
  CandlestickSeries,
  ColorType,
  createChart,
  LineSeries,
  LineStyle,
  type IChartApi,
  type UTCTimestamp,
} from 'lightweight-charts'
import type { ChartData } from '../api'

export interface Level {
  price: number
  label: string
  color: string
  dashed?: boolean
}

const OVERLAY_COLORS: Record<string, string> = {
  ema20: '#f5c542',
  ema50: '#6d8cff',
  vwap: '#c084fc',
  bb_upper: '#475569',
  bb_lower: '#475569',
}

export function PriceChart({ data, levels = [], height = 380 }: { data: ChartData; levels?: Level[]; height?: number }) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!ref.current) return
    const chart: IChartApi = createChart(ref.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: '#8a96ad', fontSize: 11 },
      grid: { vertLines: { color: '#1a2235' }, horzLines: { color: '#1a2235' } },
      rightPriceScale: { borderColor: '#232d42' },
      timeScale: { borderColor: '#232d42', timeVisible: true, secondsVisible: false },
      crosshair: { mode: 0 },
      autoSize: true,
    })
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: '#22c55e', downColor: '#ef4444', wickUpColor: '#22c55e', wickDownColor: '#ef4444', borderVisible: false,
    })
    candles.setData(data.candles.map((c) => ({ ...c, time: c.time as UTCTimestamp })))

    for (const [name, pts] of Object.entries(data.overlays)) {
      const s = chart.addSeries(LineSeries, {
        color: OVERLAY_COLORS[name] ?? '#94a3b8',
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: name,
      })
      s.setData(pts.map((p) => ({ ...p, time: p.time as UTCTimestamp })))
    }
    for (const l of levels) {
      candles.createPriceLine({
        price: l.price, color: l.color, lineWidth: 1, axisLabelVisible: true, title: l.label,
        lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid,
      })
    }
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [data, levels, height])

  return <div ref={ref} style={{ height }} className="w-full" />
}

export function EquityChart({ points, height = 220 }: { points: { time: string; r: number }[]; height?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!ref.current || points.length === 0) return
    const chart = createChart(ref.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: '#8a96ad', fontSize: 11 },
      grid: { vertLines: { visible: false }, horzLines: { color: '#1a2235' } },
      rightPriceScale: { borderColor: '#232d42' },
      timeScale: { borderColor: '#232d42' },
      autoSize: true,
    })
    const s = chart.addSeries(LineSeries, { color: '#6d8cff', lineWidth: 2, priceLineVisible: false })
    let cum = 0
    const seen = new Set<number>()
    const data = points
      .map((p) => {
        cum += p.r
        let t = Math.floor(new Date(p.time).getTime() / 1000)
        while (seen.has(t)) t += 1 // the chart needs strictly increasing times
        seen.add(t)
        return { time: t as UTCTimestamp, value: Number(cum.toFixed(3)) }
      })
      .sort((a, b) => a.time - b.time)
    s.setData(data)
    s.createPriceLine({ price: 0, color: '#475569', lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: false, title: '' })
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [points, height])
  return <div ref={ref} style={{ height }} className="w-full" />
}
