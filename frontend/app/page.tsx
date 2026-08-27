'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Wind, Waves, CloudSun, Fish, TriangleAlert, MessageSquare, Activity } from 'lucide-react';
import { useSession } from '@/components/AppShell';
import { RiskBadge } from '@/components/Panels';
import { api, formatIST, type RiskLevel } from '@/lib/api';
import { t } from '@/lib/i18n';
import { beaufortLabel, douglasLabel } from '@/lib/scales';

interface Snapshot {
  windKmh: number | null;
  gustKmh: number | null;
  waveM: number | null;
  weather: string | null;
  risk: RiskLevel | null;
  confidence: number | null;
  validTime: string | null;
  sourcesOk: number;
  sourcesTotal: number;
  unavailable: string[];
}

export default function HomePage() {
  const { lang, place, vessel } = useSession();
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    // The dashboard runs the SAME real pipeline as the chat - there is no
    // separate mock path feeding this page.
    api
      .chat(`Sea conditions near ${place.name} now`, { language: lang, vesselClass: vessel })
      .then((r) => {
        if (cancelled) return;
        const f = (k: string) => r.risk?.factors.find((x) => x.key === k) ?? null;
        const wind = f('wind');
        const gust = f('gust');
        const wave = f('wave');
        const why = r.summary.why.find((w) => w.label.toLowerCase().includes('weather'));
        setSnap({
          windKmh: wind?.observed_value ?? null,
          gustKmh: gust?.observed_value ?? null,
          waveM: wave?.observed_value ?? null,
          weather: why?.value ?? null,
          risk: r.risk?.risk_level ?? null,
          confidence: r.risk?.confidence.overall ?? null,
          validTime: r.risk?.valid_time ?? r.generated_at,
          sourcesOk: r.sources_used.filter((s) => s.available).length,
          sourcesTotal: r.sources_used.length,
          unavailable: r.sources_used.filter((s) => !s.available).map((s) => s.source_name),
        });
      })
      .catch((e) => !cancelled && setError(e?.message ?? 'Could not reach the ORCA backend.'))
      .finally(() => !cancelled && setLoading(false));

    return () => {
      cancelled = true;
    };
  }, [place.latitude, place.longitude, place.name, lang, vessel]);

  return (
    <div className="p-4 md:p-6 max-w-6xl mx-auto space-y-5">
      <div>
        <h1 className="text-lg font-semibold">{t(lang, 'brand')}</h1>
        <p className="text-xs text-ink-400">
          {t(lang, 'brandSub')} · {place.name}
        </p>
      </div>

      {/* ---- Main status ---- */}
      <section className="card card-pad">
        <div className="flex items-start justify-between gap-3 mb-4">
          <div className="label-xs">{t(lang, 'currentConditions')}</div>
          {snap?.validTime && (
            <div className="text-[11px] text-ink-400">
              {t(lang, 'updated')} {formatIST(snap.validTime)}
            </div>
          )}
        </div>

        {loading && <div className="text-sm text-ink-400 py-6">{t(lang, 'loading')}</div>}

        {error && (
          <div className="py-4">
            <p className="text-sm text-risk-high">{error}</p>
            <p className="text-xs text-ink-400 mt-1">
              Start the backend with:{' '}
              <code className="font-mono text-ink-300">uvicorn app.main:app --port 8000</code>
            </p>
          </div>
        )}

        {snap && !loading && (
          <>
            <div className="flex items-center gap-3 mb-5">
              {snap.risk && <RiskBadge level={snap.risk} lang={lang} />}
              {snap.confidence !== null && (
                <span className="text-xs text-ink-400">
                  {t(lang, 'confidence')}: {Math.round(snap.confidence * 100)}%
                </span>
              )}
            </div>

            <dl className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <Metric
                Icon={Wind}
                label={t(lang, 'wind')}
                value={snap.windKmh !== null ? `${snap.windKmh.toFixed(0)} km/h` : '—'}
                sub={snap.windKmh !== null ? beaufortLabel(snap.windKmh) : t(lang, 'unavailable')}
              />
              <Metric
                Icon={Waves}
                label={t(lang, 'waves')}
                value={snap.waveM !== null ? `${snap.waveM.toFixed(2)} m` : '—'}
                sub={snap.waveM !== null ? douglasLabel(snap.waveM) : t(lang, 'unavailable')}
              />
              <Metric
                Icon={CloudSun}
                label={t(lang, 'weather')}
                value={snap.weather ?? '—'}
                sub={snap.gustKmh !== null ? `Gusts ${snap.gustKmh.toFixed(0)} km/h` : ''}
              />
              <Metric
                Icon={Activity}
                label={t(lang, 'sources')}
                value={`${snap.sourcesOk} / ${snap.sourcesTotal}`}
                sub={snap.unavailable.length ? `${snap.unavailable.length} unavailable` : 'all available'}
              />
            </dl>

            {snap.unavailable.length > 0 && (
              <p className="mt-4 pt-3 border-t border-navy-700 text-[11px] text-amber-400/90">
                Unavailable, so confidence is reduced: {snap.unavailable.join(', ')}.
              </p>
            )}
          </>
        )}
      </section>

      {/* ---- Quick actions ---- */}
      <section>
        <h2 className="label-xs mb-2">{t(lang, 'quickActions')}</h2>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <Action href="/ask" Icon={MessageSquare} label={t(lang, 'checkSeaSafety')} />
          <Action href="/fishing-zones" Icon={Fish} label={t(lang, 'findFishingAreas')} />
          <Action href="/alerts" Icon={TriangleAlert} label={t(lang, 'viewNearbyAlerts')} />
          <Action href="/sea-conditions" Icon={Waves} label={t(lang, 'checkSeaConditions')} />
        </div>
      </section>
    </div>
  );
}

function Metric({
  Icon,
  label,
  value,
  sub,
}: {
  Icon: React.ElementType;
  label: string;
  value: string;
  sub?: string;
}) {
  return (
    <div>
      <dt className="flex items-center gap-1.5 text-[11px] text-ink-400 mb-1">
        <Icon className="h-3.5 w-3.5" aria-hidden />
        {label}
      </dt>
      <dd>
        <div className="text-base font-medium">{value}</div>
        {sub && <div className="text-[11px] text-ink-400">{sub}</div>}
      </dd>
    </div>
  );
}

function Action({ href, Icon, label }: { href: string; Icon: React.ElementType; label: string }) {
  return (
    <Link
      href={href}
      className="card card-pad hover:bg-navy-850 transition-colors flex items-center gap-3"
    >
      <Icon className="h-4 w-4 text-teal-400 shrink-0" aria-hidden />
      <span className="text-sm">{label}</span>
    </Link>
  );
}
