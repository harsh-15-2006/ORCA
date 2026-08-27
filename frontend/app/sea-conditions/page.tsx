'use client';

import { useEffect, useState } from 'react';
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from 'recharts';
import { useSession } from '@/components/AppShell';
import { api, formatIST } from '@/lib/api';
import { t } from '@/lib/i18n';
import { beaufortLabel, douglasLabel } from '@/lib/scales';

interface SeriesBlock {
  unit: string;
  evidence_kind: string;
  source: string;
  attribution: string | null;
  retrieved_at: string;
  points: { time: string; time_ist: string; value: number | null }[];
}

export default function SeaConditionsPage() {
  const { lang, place, vessel } = useSession();
  const [ocean, setOcean] = useState<any>(null);
  const [weather, setWeather] = useState<any>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setErrors([]);
    const errs: string[] = [];

    Promise.allSettled([
      api.ocean(place.latitude, place.longitude),
      api.weather(place.latitude, place.longitude),
    ])
      .then(([o, w]) => {
        if (cancelled) return;
        if (o.status === 'fulfilled') setOcean(o.value);
        else errs.push(`Marine data unavailable: ${o.reason?.message ?? 'unknown error'}`);
        if (w.status === 'fulfilled') setWeather(w.value);
        else errs.push(`Weather data unavailable: ${w.reason?.message ?? 'unknown error'}`);
        setErrors(errs);
      })
      .finally(() => !cancelled && setLoading(false));

    return () => {
      cancelled = true;
    };
  }, [place.latitude, place.longitude]);

  // Thresholds mirror the backend config for the selected vessel class.
  const waveHigh = vessel === 'mechanized' ? 4.0 : 2.0;
  const waveCritical = vessel === 'mechanized' ? 6.0 : 2.5;
  const windHigh = vessel === 'mechanized' ? 49 : 38;
  const windCritical = vessel === 'mechanized' ? 62 : 50;

  return (
    <div className="p-4 md:p-6 max-w-5xl mx-auto space-y-5">
      <div>
        <h1 className="text-lg font-semibold">{t(lang, 'navConditions')}</h1>
        <p className="text-xs text-ink-400">
          {place.name} · {place.latitude.toFixed(3)}, {place.longitude.toFixed(3)}
        </p>
      </div>

      {loading && <div className="card card-pad text-sm text-ink-400">{t(lang, 'loading')}</div>}

      {errors.map((e, i) => (
        <div key={i} className="card card-pad border-amber-500/30 text-xs text-amber-400">
          {e}
        </div>
      ))}

      {ocean?.offshore_adjustment?.applied && (
        <div className="card card-pad text-[11px] text-ink-400">
          {ocean.offshore_adjustment.note} Query point moved{' '}
          {ocean.offshore_adjustment.distance_km} km to{' '}
          <span className="font-mono text-ink-300">
            {ocean.offshore_adjustment.queried_coordinate.latitude.toFixed(4)},{' '}
            {ocean.offshore_adjustment.queried_coordinate.longitude.toFixed(4)}
          </span>
          .
        </div>
      )}

      <ChartCard
        title={t(lang, 'waves')}
        block={ocean?.series?.wave_height}
        color="#4fd1c5"
        thresholds={[
          { label: 'High', value: waveHigh, color: '#e2622f' },
          { label: 'Critical', value: waveCritical, color: '#d13438' },
        ]}
        describe={douglasLabel}
      />

      <ChartCard
        title={t(lang, 'wind')}
        block={weather?.series?.wind_speed}
        color="#7fb7d9"
        thresholds={[
          { label: 'High', value: windHigh, color: '#e2622f' },
          { label: 'Critical', value: windCritical, color: '#d13438' },
        ]}
        describe={beaufortLabel}
      />

      <ChartCard title="Sea surface temperature" block={ocean?.series?.sst} color="#d9a400" />
      <ChartCard title="Wave period" block={ocean?.series?.wave_period} color="#8a6ad9" />
    </div>
  );
}

function ChartCard({
  title,
  block,
  color,
  thresholds = [],
  describe,
}: {
  title: string;
  block?: SeriesBlock;
  color: string;
  thresholds?: { label: string; value: number; color: string }[];
  describe?: (v: number) => string;
}) {
  if (!block) return null;

  const data = block.points
    .filter((p) => p.value !== null)
    .slice(0, 48)
    .map((p) => ({
      t: new Date(p.time).toLocaleTimeString('en-IN', {
        timeZone: 'Asia/Kolkata',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }),
      value: p.value as number,
      full: p.time_ist,
    }));

  if (!data.length) return null;
  const current = data[0].value;

  return (
    <section className="card card-pad">
      <div className="flex items-start justify-between gap-3 mb-3">
        <div>
          <h2 className="text-sm font-medium">{title}</h2>
          <div className="text-[11px] text-ink-400">
            {describe ? describe(current) : `${current} ${block.unit}`}
          </div>
        </div>
        <div className="text-right">
          <div className="text-lg font-medium" style={{ color }}>
            {current.toFixed(2)} <span className="text-xs text-ink-400">{block.unit}</span>
          </div>
          <div className="text-[10px] text-ink-400 uppercase tracking-wide">
            {block.evidence_kind.replace(/_/g, ' ')}
          </div>
        </div>
      </div>

      <div className="h-40">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
            <CartesianGrid strokeDasharray="2 4" stroke="#1b2c40" />
            <XAxis dataKey="t" tick={{ fill: '#6b7c93', fontSize: 10 }} interval={5} stroke="#263a51" />
            <YAxis tick={{ fill: '#6b7c93', fontSize: 10 }} stroke="#263a51" width={44} />
            <Tooltip
              contentStyle={{
                background: '#0f1a28',
                border: '1px solid #263a51',
                borderRadius: 8,
                fontSize: 11,
              }}
              labelFormatter={(_, p: any) => p?.[0]?.payload?.full ?? ''}
              formatter={(v: any) => [`${v} ${block.unit}`, title]}
            />
            {thresholds.map((th) => (
              <ReferenceLine
                key={th.label}
                y={th.value}
                stroke={th.color}
                strokeDasharray="4 3"
                label={{ value: th.label, fill: th.color, fontSize: 9, position: 'right' }}
              />
            ))}
            <Line type="monotone" dataKey="value" stroke={color} strokeWidth={2} dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>

      <div className="mt-2 pt-2 border-t border-navy-700 text-[10px] text-ink-400">
        {block.source} · retrieved {formatIST(block.retrieved_at)}
        {block.attribution ? ` · ${block.attribution}` : ''}
      </div>
    </section>
  );
}
