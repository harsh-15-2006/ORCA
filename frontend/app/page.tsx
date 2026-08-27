'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { Wind, Waves, CloudSun, ShieldAlert, Fish, TriangleAlert, MapPin, Activity } from 'lucide-react';
import { useSession } from '@/components/AppShell';
import WhyModal from '@/components/WhyModal';
import { api, formatIST, RISK_COLOR, type OrcaResponse, type RiskLevel } from '@/lib/api';
import { t } from '@/lib/i18n';
import { beaufortLabel, douglasLabel } from '@/lib/scales';

// The headline states a CONDITION, never a permission. There is deliberately
// no "SAFE TO GO" variant — the backend's banned-phrase guard exists for the
// same reason.
const STATUS_KEY: Record<RiskLevel, string> = {
  LOW: 'statusFavourable',
  MODERATE: 'statusCaution',
  HIGH: 'statusNotAdvised',
  CRITICAL: 'statusAvoid',
};

export default function HomePage() {
  const { lang, place, vessel } = useSession();
  const router = useRouter();
  const [res, setRes] = useState<OrcaResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [whyOpen, setWhyOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    // Same real pipeline as the chat — there is no separate mock path here.
    api
      .chat(`Sea conditions near ${place.name} now`, { language: lang, vesselClass: vessel })
      .then((r) => !cancelled && setRes(r))
      .catch((e) => !cancelled && setError(e?.message ?? 'Could not reach the ORCA backend.'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [place.latitude, place.longitude, place.name, lang, vessel]);

  const risk = res?.risk ?? null;
  const level = risk?.risk_level ?? null;
  const f = (k: string) => risk?.factors.find((x) => x.key === k) ?? null;
  const wind = f('wind');
  const wave = f('wave');
  const gust = f('gust');
  const weatherWhy = res?.summary.why.find((w) =>
    ['weather', 'வானிலை', 'मौसम'].some((s) => w.label.toLowerCase().includes(s.toLowerCase()))
  );

  return (
    <div className="p-5 md:p-7 max-w-[1180px] mx-auto space-y-5">
      <div>
        <h1 className="text-[19px] font-semibold tracking-tight">{t(lang, 'dashboard')}</h1>
        <p className="mt-0.5 flex items-center gap-1 text-[11px] text-ink-400">
          <MapPin className="h-3 w-3" aria-hidden />
          {place.name}
        </p>
      </div>

      {/* ---------------- Primary status ---------------- */}
      <section className="card px-6 py-7">
        {loading && (
          <div className="py-10 text-center text-sm text-ink-400">{t(lang, 'loading')}</div>
        )}

        {error && (
          <div className="py-6">
            <p className="text-sm text-risk-high">{error}</p>
            <p className="mt-1.5 text-xs text-ink-400">
              Start the backend:{' '}
              <code className="font-mono text-ink-300">
                uvicorn app.main:app --app-dir backend --port 8000
              </code>
            </p>
          </div>
        )}

        {res && !loading && (
          <>
            <div className="text-[11px] text-ink-400">
              {place.name} ·{' '}
              {risk?.valid_time ? formatIST(risk.valid_time) : formatIST(res.generated_at)}
            </div>

            {level && (
              <h2
                className="mt-2 text-[26px] md:text-[32px] font-bold tracking-tight leading-none"
                style={{ color: RISK_COLOR[level] }}
              >
                {t(lang, STATUS_KEY[level])}
              </h2>
            )}

            {/* Metrics row — icon over label over value, as in the reference */}
            <dl className="mt-7 grid grid-cols-2 md:grid-cols-4 gap-6">
              <Metric
                Icon={CloudSun}
                label={t(lang, 'weather')}
                value={weatherWhy?.value ?? '—'}
              />
              <Metric
                Icon={Wind}
                label={t(lang, 'wind')}
                value={wind?.observed_value != null ? `${wind.observed_value.toFixed(0)} km/h` : '—'}
                sub={wind?.observed_value != null ? beaufortLabel(wind.observed_value) : undefined}
              />
              <Metric
                Icon={Waves}
                label={t(lang, 'waves')}
                value={wave?.observed_value != null ? `${wave.observed_value.toFixed(2)} m` : '—'}
                sub={wave?.observed_value != null ? douglasLabel(wave.observed_value) : undefined}
              />
              <Metric
                Icon={ShieldAlert}
                label={t(lang, 'risk')}
                value={level ? t(lang, `risk${level}`) : '—'}
                valueColor={level ? RISK_COLOR[level] : undefined}
                sub={
                  risk
                    ? `${t(lang, 'confidence')} ${Math.round(risk.confidence.overall * 100)}%`
                    : undefined
                }
              />
            </dl>

            <div className="mt-7 flex flex-wrap items-center gap-2">
              <button
                className="btn btn-primary py-1.5 px-4 text-xs tracking-wide"
                onClick={() => setWhyOpen(true)}
                disabled={!risk}
              >
                {t(lang, 'whyBtn')}
              </button>
              <button
                className="btn py-1.5 px-4 text-xs"
                onClick={() => router.push('/ask')}
              >
                {t(lang, 'askMore')}
              </button>

              {gust?.observed_value != null && (
                <span className="ml-auto text-[11px] text-ink-400">
                  {t(lang, 'gusts')} {gust.observed_value.toFixed(0)} km/h
                </span>
              )}
            </div>

            {/* Sources actually available, stated plainly */}
            <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-navy-700 pt-3 text-[11px] text-ink-400">
              <span className="flex items-center gap-1.5">
                <Activity className="h-3 w-3" aria-hidden />
                {res.sources_used.filter((s) => s.available).length}/{res.sources_used.length}{' '}
                {t(lang, 'sources')}
              </span>
              {res.sources_used
                .filter((s) => !s.available)
                .slice(0, 2)
                .map((s) => (
                  <span key={s.source_id} className="text-amber-400/90">
                    {s.source_name} — {t(lang, 'unavailable')}
                  </span>
                ))}
            </div>
          </>
        )}
      </section>

      {/* ---------------- Quick access ---------------- */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Quick href="/fishing-zones" Icon={Fish} label={t(lang, 'bestFishingZones')} />
        <Quick href="/alerts" Icon={TriangleAlert} label={t(lang, 'navAlerts')} />
        <Quick href="/sea-conditions" Icon={Waves} label={t(lang, 'checkSeaConditions')} />
        <Quick href="/sources" Icon={Activity} label={t(lang, 'sourcesTitle')} />
      </div>

      {whyOpen && res && (
        <WhyModal lang={lang} response={res} onClose={() => setWhyOpen(false)} />
      )}
    </div>
  );
}

function Metric({
  Icon,
  label,
  value,
  sub,
  valueColor,
}: {
  Icon: React.ElementType;
  label: string;
  value: string;
  sub?: string;
  valueColor?: string;
}) {
  return (
    <div className="text-center">
      <Icon className="mx-auto h-4 w-4 text-teal-400" aria-hidden />
      <dt className="mt-1.5 text-[10px] uppercase tracking-wider text-ink-400">{label}</dt>
      <dd
        className="mt-1 text-[15px] font-medium leading-tight"
        style={valueColor ? { color: valueColor } : undefined}
      >
        {value}
      </dd>
      {sub && <dd className="mt-0.5 text-[10px] text-ink-400 leading-tight">{sub}</dd>}
    </div>
  );
}

function Quick({
  href,
  Icon,
  label,
}: {
  href: string;
  Icon: React.ElementType;
  label: string;
}) {
  return (
    <Link
      href={href}
      className="card px-4 py-5 hover:border-navy-600 hover:bg-navy-850 transition-colors"
    >
      <Icon className="h-4 w-4 text-teal-400" aria-hidden />
      <div className="mt-3 text-[13px] font-medium">{label}</div>
    </Link>
  );
}
