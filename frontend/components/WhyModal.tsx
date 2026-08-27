'use client';

import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { RISK_COLOR, type OrcaResponse, type RiskLevel } from '@/lib/api';
import { t, type Lang } from '@/lib/i18n';

/**
 * "Why does ORCA recommend this?" — the explainability surface.
 *
 * Everything shown here is read from the response. Observed values and
 * thresholds come from the deterministic risk engine, agent verdicts from the
 * agents that actually ran, and the dataset chips from the sources that
 * actually returned. Nothing on this panel is written for effect.
 */
export default function WhyModal({
  lang,
  response,
  onClose,
}: {
  lang: Lang;
  response: OrcaResponse;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', onKey);
    ref.current?.focus();
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const risk = response.risk;
  const factors = risk?.factors ?? [];

  // Agent verdicts, derived from real agent results rather than authored copy.
  const verdicts: { agent: string; verdict: string; ok: boolean }[] = [];
  for (const r of response.agent_results) {
    const label = AGENT_LABEL[r.agent];
    if (!label) continue;
    if (r.status === 'skipped') continue;
    verdicts.push({
      agent: label,
      verdict: r.status === 'completed' ? r.summary || 'Completed' : verdictForStatus(r.status),
      ok: r.status === 'completed',
    });
  }

  const conf = risk?.confidence.overall ?? null;

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center overflow-y-auto bg-black/70 p-4 py-10"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={t(lang, 'whyTitle')}
    >
      <div
        ref={ref}
        tabIndex={-1}
        className="w-full max-w-[560px] rounded-xl border border-navy-600 bg-navy-900 shadow-2xl outline-none"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-3 px-5 pt-5 pb-4">
          <div>
            <div className="label-xs text-teal-400">{t(lang, 'explainableDecision')}</div>
            <h2 className="mt-1 text-[17px] font-semibold">{t(lang, 'whyTitle')}</h2>
          </div>
          <button
            onClick={onClose}
            className="text-ink-400 hover:text-ink-100 -mt-1"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Primary factors — observed vs threshold */}
        {factors.length > 0 && (
          <section className="px-5 pb-4">
            <div className="label-xs mb-2">{t(lang, 'primaryFactors')}</div>
            <div className="space-y-1.5">
              {factors.map((f) => (
                <div
                  key={f.key}
                  className="flex items-center justify-between gap-3 rounded-lg bg-navy-850 border border-navy-700 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium">{f.label}</div>
                    <div className="text-[11px] text-ink-400 mt-0.5">
                      {f.observed_value !== null
                        ? `${t(lang, 'observed')}: ${fmt(f.observed_value)} ${f.unit ?? ''}`
                        : `${t(lang, 'observed')}: —`}
                      {f.threshold_label ? ` · ${t(lang, 'threshold')}: ${f.threshold_label}` : ''}
                    </div>
                  </div>
                  {f.band && <BandChip level={f.band} lang={lang} />}
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Agent consensus */}
        {verdicts.length > 0 && (
          <section className="px-5 pb-4">
            <div className="label-xs mb-2">{t(lang, 'agentConsensus')}</div>
            <dl className="space-y-1.5">
              {verdicts.map((v) => (
                <div key={v.agent} className="flex items-baseline justify-between gap-4">
                  <dt className="text-[12px] text-ink-300 shrink-0">{v.agent}</dt>
                  <dd
                    className={`text-[12px] text-right ${
                      v.ok ? 'text-ink-100' : 'text-amber-400'
                    }`}
                  >
                    {v.verdict}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        )}

        {/* Data actually used */}
        <section className="px-5 pb-4">
          <div className="label-xs mb-2">{t(lang, 'dataUsed')}</div>
          <div className="flex flex-wrap gap-1.5">
            {response.sources_used.map((s) => (
              <span
                key={s.source_id}
                className={`chip py-1 text-[11px] ${
                  s.available ? '' : 'border-amber-500/40 text-amber-400'
                }`}
              >
                {s.source_name}
                {!s.available && ` — ${t(lang, 'unavailable')}`}
              </span>
            ))}
          </div>
        </section>

        {/* What ORCA does not know — kept visible, not hidden */}
        {response.summary.unknowns.length > 0 && (
          <section className="px-5 pb-4">
            <div className="label-xs mb-2 text-amber-400/90">
              {t(lang, 'whatOrcaDoesntKnow')}
            </div>
            <ul className="space-y-1">
              {response.summary.unknowns.slice(0, 4).map((u, i) => (
                <li key={i} className="text-[11px] text-ink-300 leading-snug">
                  • {u}
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* Confidence */}
        {conf !== null && (
          <div className="flex items-center justify-between border-t border-navy-700 px-5 py-3.5">
            <span className="text-[12px] text-ink-300">{t(lang, 'finalConfidence')}</span>
            <span className="text-lg font-semibold text-teal-400">
              {Math.round(conf * 100)}%
            </span>
          </div>
        )}

        <p className="px-5 pb-5 text-[10px] leading-snug text-ink-400">
          {t(lang, 'deterministicNote')}
        </p>
      </div>
    </div>
  );
}

function BandChip({ level, lang }: { level: RiskLevel; lang: Lang }) {
  return (
    <span
      className="shrink-0 rounded px-2 py-0.5 text-[10px] font-semibold tracking-wide"
      style={{ color: RISK_COLOR[level], background: `${RISK_COLOR[level]}18` }}
    >
      {t(lang, `risk${level}`)}
    </span>
  );
}

function fmt(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(2).replace(/\.?0+$/, '');
}

const AGENT_LABEL: Record<string, string> = {
  weather_intelligence: 'Weather Agent',
  ocean_analytics: 'Ocean Agent',
  geospatial_reasoning: 'Geospatial Agent',
  risk_assessment: 'Risk Agent',
  data_discovery: 'Discovery Agent',
};

function verdictForStatus(status: string): string {
  switch (status) {
    case 'unavailable':
      return 'Source unavailable';
    case 'failed':
      return 'Failed — excluded';
    default:
      return status;
  }
}
