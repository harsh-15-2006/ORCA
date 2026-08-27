'use client';

import { useEffect, useState } from 'react';
import { CheckCircle2, AlertTriangle, XCircle, MinusCircle, ExternalLink } from 'lucide-react';
import { useSession } from '@/components/AppShell';
import { api, formatIST } from '@/lib/api';
import { t } from '@/lib/i18n';

const STATUS_META: Record<string, { Icon: React.ElementType; color: string; key: string }> = {
  verified_working: { Icon: CheckCircle2, color: '#1f9d76', key: 'verified' },
  verified_with_limitations: { Icon: AlertTriangle, color: '#d9a400', key: 'verifiedLimits' },
  not_verified_requires_credentials: { Icon: XCircle, color: '#e2622f', key: 'notVerified' },
};

export default function SourcesPage() {
  const { lang } = useSession();
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .sources()
      .then(setData)
      .catch((e) => setError(e?.message ?? 'Could not load the source registry.'));
  }, []);

  if (error) return <div className="p-6 text-sm text-risk-high">{error}</div>;
  if (!data) return <div className="p-6 text-sm text-ink-400">{t(lang, 'loading')}</div>;

  return (
    <div className="p-4 md:p-6 max-w-4xl mx-auto space-y-5">
      <div>
        <h1 className="text-lg font-semibold">{t(lang, 'sourcesTitle')}</h1>
        <p className="text-xs text-ink-400 mt-1 leading-snug">{t(lang, 'sourcesIntro')}</p>
        <p className="text-[11px] text-ink-400 mt-1">
          Registry v{data.registry_version} · verified {data.verified_on}
        </p>
      </div>

      <section className="space-y-3">
        {data.sources.map((s: any) => {
          const meta = STATUS_META[s.verified_status] ?? {
            Icon: MinusCircle,
            color: '#6b7c93',
            key: 'unavailable',
          };
          const { Icon } = meta;
          return (
            <article key={s.id} className="card card-pad">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="text-sm font-medium">{s.name}</h2>
                  <p className="text-[11px] text-ink-400 mt-0.5">{s.provider}</p>
                </div>
                <span
                  className="flex items-center gap-1.5 text-[11px] font-medium shrink-0"
                  style={{ color: meta.color }}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden />
                  {t(lang, meta.key)}
                </span>
              </div>

              <div className="mt-2 flex flex-wrap gap-1">
                {s.categories.map((c: string) => (
                  <span key={c} className="chip py-0.5 text-[10px]">
                    {c}
                  </span>
                ))}
                {s.auth_required && (
                  <span className="chip py-0.5 text-[10px] text-amber-400">auth required</span>
                )}
              </div>

              {s.variables?.length > 0 && (
                <div className="mt-2.5">
                  <div className="label-xs mb-1">Variables used</div>
                  <div className="flex flex-wrap gap-1">
                    {s.variables.map((v: any) => (
                      <span key={v.api_name} className="text-[10px] font-mono text-ink-300">
                        {v.api_name}
                        <span className="text-ink-400"> ({v.unit})</span>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              <p className="mt-2.5 text-[11px] text-ink-300 leading-snug">{s.reliability_notes}</p>

              {s.known_limitations?.length > 0 && (
                <ul className="mt-2 space-y-0.5">
                  {s.known_limitations.map((l: string, i: number) => (
                    <li key={i} className="text-[11px] text-amber-400/90">
                      • {l}
                    </li>
                  ))}
                </ul>
              )}

              <dl className="mt-3 pt-2.5 border-t border-navy-700 space-y-1 text-[11px]">
                <div className="flex gap-2">
                  <dt className="text-ink-400 shrink-0">{t(lang, 'licence')}:</dt>
                  <dd className="text-ink-300">{s.licence}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="text-ink-400 shrink-0">{t(lang, 'attribution')}:</dt>
                  <dd className="text-ink-300">{s.attribution}</dd>
                </div>
                {s.observed_coverage_pct !== undefined && (
                  <div className="flex gap-2">
                    <dt className="text-ink-400 shrink-0">Measured coverage:</dt>
                    <dd className="text-ink-300">
                      {s.observed_coverage_pct}% · latest {s.observed_latest}
                    </dd>
                  </div>
                )}
              </dl>
            </article>
          );
        })}
      </section>

      {/* GIS layers actually installed */}
      <section>
        <h2 className="label-xs mb-2">GIS layers installed</h2>
        <div className="space-y-2">
          {Object.entries(data.gis_layers_installed ?? {}).map(([id, l]: [string, any]) => (
            <div key={id} className="card card-pad">
              <div className="flex items-start justify-between gap-3">
                <h3 className="text-sm">{l.name}</h3>
                <span className="chip py-0.5 text-[10px]">
                  {l.is_live ? 'live' : 'static reference'}
                </span>
              </div>
              <dl className="mt-2 space-y-1 text-[11px]">
                <div className="flex gap-2">
                  <dt className="text-ink-400">Downloaded:</dt>
                  <dd className="text-ink-300">{formatIST(l.downloaded_at)}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="text-ink-400">Features:</dt>
                  <dd className="text-ink-300">{l.feature_count}</dd>
                </div>
                {l.dataset_version && (
                  <div className="flex gap-2">
                    <dt className="text-ink-400">Version:</dt>
                    <dd className="text-ink-300 font-mono">{l.dataset_version}</dd>
                  </div>
                )}
                <div className="flex gap-2">
                  <dt className="text-ink-400">{t(lang, 'licence')}:</dt>
                  <dd className="text-ink-300">{l.licence}</dd>
                </div>
              </dl>
              <p className="mt-2 text-[11px] text-ink-400 leading-snug">{l.notes}</p>
            </div>
          ))}
          {(data.gis_layers_missing ?? []).length > 0 && (
            <div className="card card-pad border-amber-500/30">
              <p className="text-xs text-amber-400">
                Not installed, and therefore reported as unavailable rather than substituted:{' '}
                {data.gis_layers_missing.join(', ')}
              </p>
            </div>
          )}
        </div>
      </section>

      {/* Explicitly NOT integrated */}
      <section>
        <h2 className="label-xs mb-2">{t(lang, 'notIntegrated')}</h2>
        <div className="space-y-2">
          {data.not_integrated.map((n: any) => (
            <div key={n.id} className="card card-pad border-navy-600">
              <h3 className="text-sm">{n.name}</h3>
              <p className="text-[11px] text-ink-300 mt-1 leading-snug">{n.reason}</p>
            </div>
          ))}
        </div>
      </section>

      <p className="text-[11px] text-ink-400 leading-snug border-t border-navy-700 pt-3">
        {data.verification_note}
      </p>
    </div>
  );
}
