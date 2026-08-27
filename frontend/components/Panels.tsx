'use client';

import { useState } from 'react';
import clsx from 'clsx';
import {
  Check,
  Loader2,
  Circle,
  CircleSlash,
  TriangleAlert,
  ShieldCheck,
  ShieldAlert,
  OctagonAlert,
  ChevronDown,
  Info,
} from 'lucide-react';
import {
  RISK_COLOR,
  formatIST,
  type AgentEvent,
  type AgentResult,
  type EvidenceCard,
  type OrcaResponse,
  type RiskLevel,
} from '@/lib/api';
import { t, type Lang } from '@/lib/i18n';

// Risk is never conveyed by colour alone - each level has a distinct icon and
// an explicit text label (accessibility requirement).
const RISK_ICON: Record<RiskLevel, React.ElementType> = {
  LOW: ShieldCheck,
  MODERATE: ShieldAlert,
  HIGH: TriangleAlert,
  CRITICAL: OctagonAlert,
};

export function RiskBadge({ level, lang, size = 'md' }: { level: RiskLevel; lang: Lang; size?: 'sm' | 'md' }) {
  const Icon = RISK_ICON[level];
  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1.5 rounded-md font-semibold border',
        size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs'
      )}
      style={{
        color: RISK_COLOR[level],
        borderColor: `${RISK_COLOR[level]}66`,
        background: `${RISK_COLOR[level]}14`,
      }}
    >
      <Icon className={size === 'sm' ? 'h-3 w-3' : 'h-3.5 w-3.5'} aria-hidden />
      {t(lang, `risk${level}`)}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Agent activity - reflects REAL backend execution, never simulated progress
// ---------------------------------------------------------------------------

const AGENT_ORDER = [
  'user_interaction',
  'planner',
  'data_discovery',
  'weather_intelligence',
  'ocean_analytics',
  'geospatial_reasoning',
  'risk_assessment',
  'visualization',
];

const AGENT_LABEL: Record<string, string> = {
  user_interaction: 'User Interaction',
  planner: 'Planner',
  data_discovery: 'Marine Data Discovery',
  weather_intelligence: 'Weather Intelligence',
  ocean_analytics: 'Ocean Analytics',
  geospatial_reasoning: 'Geospatial Reasoning',
  risk_assessment: 'Risk Assessment',
  visualization: 'Report Generation',
};

export function AgentActivity({
  lang,
  events,
  results,
  running,
}: {
  lang: Lang;
  events: AgentEvent[];
  results?: AgentResult[];
  running: boolean;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  // Latest event per agent wins; only agents that actually ran are shown.
  const latest = new Map<string, AgentEvent>();
  for (const e of events) latest.set(e.agent, e);
  const resultByAgent = new Map((results ?? []).map((r) => [r.agent, r]));

  const shown = AGENT_ORDER.filter((a) => latest.has(a) || resultByAgent.has(a));

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between mb-2">
        <div className="label-xs">{t(lang, 'agentActivity')}</div>
        {running && (
          <span className="text-[11px] text-teal-400 flex items-center gap-1.5">
            <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
            {t(lang, 'thinking')}
          </span>
        )}
      </div>

      {shown.length === 0 && (
        <div className="text-xs text-ink-400 py-2">
          Agent steps appear here as they actually execute.
        </div>
      )}

      {shown.map((agent) => {
        const ev = latest.get(agent);
        const res = resultByAgent.get(agent);
        const status = res?.status ?? ev?.status ?? 'pending';
        const summary = res?.summary || ev?.summary || '';
        const duration = res?.duration_ms ?? ev?.duration_ms ?? null;
        const details = res?.detail_lines ?? ev?.detail_lines ?? [];
        const sources = res?.sources ?? [];
        const open = !!expanded[agent];

        let Icon = Circle;
        let colour = 'text-ink-400';
        if (status === 'completed') {
          Icon = Check;
          colour = 'text-teal-400';
        } else if (status === 'running') {
          Icon = Loader2;
          colour = 'text-sea-300';
        } else if (status === 'unavailable') {
          Icon = CircleSlash;
          colour = 'text-amber-400';
        } else if (status === 'failed') {
          Icon = TriangleAlert;
          colour = 'text-risk-high';
        } else if (status === 'skipped') {
          Icon = CircleSlash;
          colour = 'text-ink-400';
        }

        const canExpand = details.length > 0 || sources.length > 0;

        return (
          <div key={agent} className="rounded-md border border-navy-700 bg-navy-850">
            <button
              className="w-full flex items-start gap-2.5 px-2.5 py-2 text-left"
              onClick={() => canExpand && setExpanded((e) => ({ ...e, [agent]: !open }))}
              aria-expanded={canExpand ? open : undefined}
              disabled={!canExpand}
            >
              <Icon
                className={clsx('h-3.5 w-3.5 mt-0.5 shrink-0', colour, status === 'running' && 'animate-spin')}
                aria-hidden
              />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="text-xs font-medium truncate">{AGENT_LABEL[agent] ?? agent}</span>
                  {duration !== null && (
                    <span className="text-[10px] text-ink-400 font-mono shrink-0">
                      {duration.toFixed(0)} ms
                    </span>
                  )}
                </span>
                {summary && <span className="block text-[11px] text-ink-300 mt-0.5">{summary}</span>}
                <span className="sr-only">{status}</span>
              </span>
              {canExpand && (
                <ChevronDown
                  className={clsx('h-3.5 w-3.5 text-ink-400 shrink-0 transition-transform', open && 'rotate-180')}
                  aria-hidden
                />
              )}
            </button>

            {open && (
              <div className="px-2.5 pb-2.5 pt-0 space-y-1.5 border-t border-navy-700 mt-0.5">
                {details.map((d, i) => (
                  <div key={i} className="text-[11px] text-ink-300 leading-snug pt-1.5">
                    {d}
                  </div>
                ))}
                {sources.length > 0 && (
                  <div className="pt-1">
                    <div className="label-xs mb-1">{t(lang, 'sources')}</div>
                    {sources.map((s, i) => (
                      <div key={i} className="flex items-start gap-1.5 text-[11px]">
                        <span
                          className={clsx(
                            'inline-block h-1.5 w-1.5 rounded-full mt-1.5 shrink-0',
                            s.available ? 'bg-teal-400' : 'bg-amber-400'
                          )}
                          aria-hidden
                        />
                        <span className="text-ink-300">
                          {s.source_name}
                          {!s.available && (
                            <span className="text-amber-400"> — {t(lang, 'unavailable')}</span>
                          )}
                          {s.detail && <span className="block text-ink-400">{s.detail}</span>}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Evidence
// ---------------------------------------------------------------------------

const KIND_LABEL: Record<string, string> = {
  forecast: 'Forecast',
  direct_observation: 'Observation',
  model_derived_observation: 'Model analysis',
  satellite_composite: 'Satellite composite',
  model_derived_indicator: 'Model estimate',
  orca_derived: 'ORCA-derived',
  static_reference_dataset: 'Static reference',
  official_advisory: 'Official advisory',
  user_provided: 'User provided',
  demo_data: 'DEMO DATA',
};

export function EvidencePanel({ lang, evidence }: { lang: Lang; evidence: EvidenceCard[] }) {
  if (!evidence.length) {
    return <div className="text-xs text-ink-400">No evidence recorded for this result.</div>;
  }
  return (
    <div className="space-y-2">
      <div className="label-xs">{t(lang, 'evidence')}</div>
      {evidence.map((e, i) => (
        <div key={i} className="rounded-md border border-navy-700 bg-navy-850 p-2.5">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-xs font-medium">{e.title}</span>
            {e.value_text && <span className="text-xs font-mono text-teal-400">{e.value_text}</span>}
          </div>
          <div className="mt-1 flex flex-wrap gap-1">
            <span className="chip py-0.5 text-[10px]">{KIND_LABEL[e.evidence_kind] ?? e.evidence_kind}</span>
            {e.dataset_id && <span className="chip py-0.5 text-[10px] font-mono">{e.dataset_id}</span>}
          </div>
          <dl className="mt-1.5 space-y-0.5 text-[11px] text-ink-400">
            <div className="flex gap-2">
              <dt className="shrink-0">{t(lang, 'source')}:</dt>
              <dd className="text-ink-300">{e.source_name}</dd>
            </div>
            {e.valid_time && (
              <div className="flex gap-2">
                <dt className="shrink-0">Valid:</dt>
                <dd className="text-ink-300">{formatIST(e.valid_time)}</dd>
              </div>
            )}
            <div className="flex gap-2">
              <dt className="shrink-0">Retrieved:</dt>
              <dd className="text-ink-300">{formatIST(e.retrieved_at)}</dd>
            </div>
            {e.coordinate && (
              <div className="flex gap-2">
                <dt className="shrink-0">Coordinate:</dt>
                <dd className="text-ink-300 font-mono">
                  {e.coordinate.latitude.toFixed(3)}, {e.coordinate.longitude.toFixed(3)}
                </dd>
              </div>
            )}
          </dl>
          {e.limitations.length > 0 && (
            <ul className="mt-1.5 pt-1.5 border-t border-navy-700 space-y-0.5">
              {e.limitations.map((l, j) => (
                <li key={j} className="text-[10px] text-amber-400/90 flex gap-1.5">
                  <Info className="h-3 w-3 shrink-0 mt-0.5" aria-hidden />
                  {l}
                </li>
              ))}
            </ul>
          )}
          {e.attribution && (
            <div className="mt-1.5 text-[10px] text-ink-400 italic">{e.attribution}</div>
          )}
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Structured assessment card (chat response UX - not a wall of text)
// ---------------------------------------------------------------------------

export function AssessmentCard({
  lang,
  response,
  onShowEvidence,
}: {
  lang: Lang;
  response: OrcaResponse;
  onShowEvidence?: () => void;
}) {
  const { summary, risk, fishing_potential: fp } = response;
  const conf = risk?.confidence.overall ?? null;

  return (
    <div className="card card-pad space-y-3">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm leading-snug">{summary.headline}</p>
        {summary.risk_level && <RiskBadge level={summary.risk_level} lang={lang} />}
      </div>

      {summary.why.length > 0 && (
        <div>
          <div className="label-xs mb-1.5">{t(lang, 'why')}</div>
          <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">
            {summary.why.map((w, i) => (
              <div key={i} title={w.basis}>
                <div className="text-[10px] text-ink-400">{w.label}</div>
                <div className="text-xs text-ink-100">{w.value}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {fp && (
        <div className="rounded-md border border-navy-700 bg-navy-850 p-2.5">
          <div className="label-xs mb-1">{t(lang, 'fishingPotential')}</div>
          {fp.sufficient_data && fp.ranked.length > 0 ? (
            <div className="space-y-1">
              {fp.ranked.slice(0, 3).map((c, i) => (
                <div key={i} className="flex items-center justify-between text-xs">
                  <span className="font-mono text-ink-300">
                    {c.coordinate.latitude.toFixed(3)}, {c.coordinate.longitude.toFixed(3)}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="text-ink-400 text-[10px]">{c.distance_km?.toFixed(0)} km</span>
                    <span className="font-semibold text-teal-400">{c.score?.toFixed(0)}/100</span>
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-xs text-amber-400">
              {t(lang, 'insufficientData')}
              {fp.insufficient_reason && (
                <span className="block text-[11px] text-ink-400 mt-1">{fp.insufficient_reason}</span>
              )}
            </div>
          )}
          <div className="mt-2 pt-2 border-t border-navy-700 text-[10px] text-ink-400">
            {t(lang, 'orcaDerived')}
          </div>
        </div>
      )}

      <div className="flex items-center justify-between gap-3 pt-1 border-t border-navy-700">
        <div className="flex items-center gap-4">
          {conf !== null && (
            <div>
              <div className="text-[10px] text-ink-400">{t(lang, 'confidence')}</div>
              <div className="flex items-center gap-1.5">
                <div className="h-1.5 w-16 rounded-full bg-navy-700 overflow-hidden">
                  <div
                    className="h-full bg-teal-500"
                    style={{ width: `${Math.round(conf * 100)}%` }}
                  />
                </div>
                <span className="text-xs font-mono">{Math.round(conf * 100)}%</span>
              </div>
            </div>
          )}
          <div>
            <div className="text-[10px] text-ink-400">{t(lang, 'sources')}</div>
            <div className="text-xs">
              {response.sources_used.filter((s) => s.available).length} /{' '}
              {response.sources_used.length}
            </div>
          </div>
        </div>
        {onShowEvidence && (
          <button className="btn py-1 px-2 text-[11px]" onClick={onShowEvidence}>
            {t(lang, 'viewReasoning')}
          </button>
        )}
      </div>

      {summary.action && (
        <div className="rounded-md bg-navy-850 border border-navy-700 p-2.5">
          <div className="label-xs mb-1">{t(lang, 'recommendedAction')}</div>
          <p className="text-xs text-ink-200 leading-snug">{summary.action}</p>
        </div>
      )}

      {summary.unknowns.length > 0 && (
        <details className="rounded-md border border-amber-500/25 bg-amber-500/5 p-2.5">
          <summary className="label-xs cursor-pointer text-amber-400/90">
            {t(lang, 'whatOrcaDoesntKnow')} ({summary.unknowns.length})
          </summary>
          <ul className="mt-1.5 space-y-1">
            {summary.unknowns.map((u, i) => (
              <li key={i} className="text-[11px] text-ink-300 leading-snug">
                • {u}
              </li>
            ))}
          </ul>
        </details>
      )}

      {risk?.warnings && risk.warnings.length > 0 && (
        <div className="space-y-1">
          {risk.warnings.map((w, i) => (
            <div
              key={i}
              className="flex gap-1.5 text-[11px] text-amber-300 bg-amber-500/10 border border-amber-500/25 rounded-md p-2"
            >
              <TriangleAlert className="h-3.5 w-3.5 shrink-0 mt-0.5" aria-hidden />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
