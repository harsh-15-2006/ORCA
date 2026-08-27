'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { Send, MapPin, Check, Loader2, CircleSlash, TriangleAlert, Circle } from 'lucide-react';
import clsx from 'clsx';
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
import MarineMap from '@/components/MarineMap';
import LayerChips, { type LayerKey } from '@/components/LayerChips';
import WhyModal from '@/components/WhyModal';
import { AssessmentCard, EvidencePanel } from '@/components/Panels';
import {
  streamChat,
  formatIST,
  type AgentEvent,
  type MapLayer,
  type OrcaResponse,
} from '@/lib/api';
import { EXAMPLE_QUERIES, t } from '@/lib/i18n';

interface Turn {
  id: string;
  question: string;
  response?: OrcaResponse;
  events: AgentEvent[];
  error?: string;
  running: boolean;
}

const AGENT_LABEL: Record<string, string> = {
  user_interaction: 'Query received',
  planner: 'Intent identified · plan built',
  data_discovery: 'Sources selected',
  weather_intelligence: 'Weather retrieved',
  ocean_analytics: 'Ocean conditions retrieved',
  geospatial_reasoning: 'Geospatial checks run',
  risk_assessment: 'Risk computed',
  visualization: 'Report generated',
};

export default function AskPage() {
  const { lang, place, vessel, setPlace } = useSession();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [whyOpen, setWhyOpen] = useState(false);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [layers, setLayers] = useState<Set<LayerKey>>(new Set(['waves', 'restricted']));
  const convIdRef = useRef<string | undefined>(undefined);
  const bottomRef = useRef<HTMLDivElement>(null);

  const active = turns[turns.length - 1];
  const latest = [...turns].reverse().find((x) => x.response)?.response;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [turns.length, active?.response?.analysis_id]);

  useEffect(() => {
    const loc = latest?.understanding?.location;
    if (loc?.coordinate) {
      const { latitude, longitude } = loc.coordinate;
      if (Math.abs(latitude - place.latitude) > 0.01 || Math.abs(longitude - place.longitude) > 0.01) {
        setPlace({ name: loc.name, latitude, longitude });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.analysis_id]);

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    setInput('');
    setBusy(true);
    const id = `${Date.now()}`;
    setTurns((prev) => [...prev, { id, question: q, events: [], running: true }]);
    const patch = (fn: (t: Turn) => Turn) =>
      setTurns((prev) => prev.map((tn) => (tn.id === id ? fn(tn) : tn)));

    await streamChat(q, {
      conversationId: convIdRef.current,
      language: lang,
      vesselClass: vessel,
      onEvent: (e) => patch((tn) => ({ ...tn, events: [...tn.events, e] })),
      onResult: (r) => {
        convIdRef.current = r.conversation_id;
        patch((tn) => ({ ...tn, response: r, running: false }));
      },
      onError: (msg) => patch((tn) => ({ ...tn, error: msg, running: false })),
    }).catch((err) => patch((tn) => ({ ...tn, error: String(err?.message ?? err), running: false })));

    patch((tn) => ({ ...tn, running: false }));
    setBusy(false);
  }

  // ---- Map layers filtered by the active chips -----------------------------
  const pfzLayer = latest?.map_layers.find((l) => l.layer_id === 'fishing_potential');
  const geo = latest?.geospatial;
  // The EEZ IS a real geofence and is always installed; MPA data is not
  // bundled, so the chip is honest about which one is being drawn.
  const restrictedAvailable = true;
  const mpaMissing = (geo?.layers_unavailable ?? []).includes('marine_protected_areas');

  const visibleLayers: MapLayer[] = useMemo(() => {
    const out: MapLayer[] = [];
    for (const l of latest?.map_layers ?? []) {
      if (l.layer_id === 'fishing_potential' && !layers.has('pfz')) continue;
      if (l.layer_id === 'india_eez' && !layers.has('restricted')) continue;
      out.push(l);
    }
    return out;
  }, [latest, layers]);

  const waveChart = latest?.charts.find((c) => c.chart_id === 'wave_height');
  const windChart = latest?.charts.find((c) => c.chart_id === 'wind_speed');
  const chart = layers.has('wind') && windChart ? windChart : waveChart ?? windChart;

  return (
    <div className="mx-auto max-w-[1180px] p-5 md:p-7 space-y-4">
      <div>
        <h1 className="text-[19px] font-semibold tracking-tight">{t(lang, 'navAsk')}</h1>
        <p className="mt-0.5 flex items-center gap-1 text-[11px] text-ink-400">
          <MapPin className="h-3 w-3" aria-hidden />
          {place.name}
        </p>
      </div>

      {/* ---------------- Suggested queries ---------------- */}
      {turns.length === 0 && (
        <section className="card p-4">
          <div className="label-xs mb-2">{t(lang, 'suggestedQueries')}</div>
          <div className="space-y-1.5">
            {EXAMPLE_QUERIES[lang].map((ex) => (
              <button
                key={ex}
                onClick={() => ask(ex)}
                className="w-full rounded-md border border-navy-700 bg-navy-850 px-3 py-2.5 text-left text-[13px] hover:bg-navy-800 hover:border-navy-600 transition-colors"
              >
                {ex}
              </button>
            ))}
          </div>
        </section>
      )}

      {/* ---------------- Conversation ---------------- */}
      <section className="space-y-3">
        {turns.map((tn) => (
          <div key={tn.id} className="space-y-2.5">
            <div className="flex justify-end">
              <p className="max-w-[85%] rounded-lg border border-teal-500/30 bg-teal-600/15 px-3.5 py-2 text-[13px]">
                {tn.question}
              </p>
            </div>

            {tn.running && !tn.response && (
              <div className="card p-4">
                <div className="flex items-center gap-2 text-[12px] text-teal-400">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                  {t(lang, 'thinking')}
                </div>
                <ThinkingList events={tn.events} />
              </div>
            )}

            {tn.error && (
              <div className="card p-4 border-risk-high/40">
                <p className="text-xs text-risk-high">{tn.error}</p>
                <button className="btn mt-2 py-1 px-2 text-[11px]" onClick={() => ask(tn.question)}>
                  {t(lang, 'retry')}
                </button>
              </div>
            )}

            {tn.response && (
              <>
                <AssessmentCard
                  lang={lang}
                  response={tn.response}
                  onShowEvidence={() => setEvidenceOpen((v) => !v)}
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    className="btn btn-primary py-1.5 px-4 text-[11px] tracking-wide"
                    onClick={() => setWhyOpen(true)}
                    disabled={!tn.response.risk}
                  >
                    {t(lang, 'whyBtn')}
                  </button>
                  <button
                    className="btn py-1.5 px-3 text-[11px]"
                    onClick={() => setEvidenceOpen((v) => !v)}
                  >
                    {t(lang, 'viewReasoning')}
                  </button>
                </div>
                {tn.response.understanding?.needs_clarification && (
                  <div className="card p-3 text-[12px] text-ink-200">
                    {tn.response.understanding.clarification_question}
                  </div>
                )}
              </>
            )}
          </div>
        ))}
        <div ref={bottomRef} />
      </section>

      {/* ---------------- Input ---------------- */}
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
      >
        <input
          className="input py-2.5"
          placeholder={t(lang, 'askPlaceholder')}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={busy}
          aria-label={t(lang, 'askPlaceholder')}
        />
        <button
          type="submit"
          className="btn btn-primary px-4 shrink-0"
          disabled={busy || !input.trim()}
          aria-label={t(lang, 'send')}
        >
          <Send className="h-4 w-4" aria-hidden />
        </button>
      </form>

      {/* ---------------- Marine map + geofence layers ---------------- */}
      <section className="card overflow-hidden">
        <div className="flex items-center justify-between px-4 pt-3.5 pb-2">
          <div className="label-xs">{t(lang, 'marineMap')}</div>
          <div className="text-[10px] text-ink-400">{place.name}</div>
        </div>
        <div className="relative h-[340px] md:h-[420px] border-y border-navy-700">
          <MarineMap
            lang={lang}
            center={place}
            layers={visibleLayers}
            className="absolute inset-0"
            onPick={(lat, lon) =>
              setPlace({ name: `${lat.toFixed(3)}, ${lon.toFixed(3)}`, latitude: lat, longitude: lon })
            }
          />
        </div>
        <div className="px-4 py-3">
          <LayerChips
            lang={lang}
            active={layers}
            onToggle={(k) =>
              setLayers((prev) => {
                const next = new Set(prev);
                next.has(k) ? next.delete(k) : next.add(k);
                return next;
              })
            }
            restrictedAvailable={restrictedAvailable}
            restrictedNote={mpaMissing ? t(lang, 'noRestrictionData') : undefined}
            pfzAvailable={!!pfzLayer}
            chlorophyllAvailable={!!pfzLayer}
          />

          {/* Geofence status, stated plainly */}
          {geo && (
            <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-400">
              {geo.inside_eez !== null && (
                <span className={geo.inside_eez ? 'text-teal-400' : 'text-amber-400'}>
                  {geo.inside_eez ? '✓ Inside Indian EEZ' : '⚠ Outside mapped Indian EEZ'}
                </span>
              )}
              {geo.distance_to_coast_km != null && (
                <span>{geo.distance_to_coast_km.toFixed(1)} km from coast</span>
              )}
              {geo.zone_hits?.length > 0 && (
                <span className="text-amber-400">
                  {geo.zone_hits.length} restricted-zone hit(s)
                </span>
              )}
              {mpaMissing && (
                <span className="text-amber-400/80">{t(lang, 'noRestrictionData')}</span>
              )}
            </div>
          )}
        </div>
      </section>

      {/* ---------------- Conditions timeline ---------------- */}
      {chart && chart.series.length > 0 && (
        <section className="card p-4">
          <div className="label-xs mb-3">
            {t(lang, 'conditionsTimeline')} — {chart.label} ({chart.unit})
          </div>
          <div className="h-40">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart
                data={chart.series
                  .filter((p) => p.value !== null)
                  .slice(0, 48)
                  .map((p) => ({
                    t: new Date(p.time).toLocaleTimeString('en-IN', {
                      timeZone: 'Asia/Kolkata',
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    }),
                    v: p.value as number,
                    full: formatIST(p.time),
                  }))}
                margin={{ top: 4, right: 10, left: -22, bottom: 0 }}
              >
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
                  formatter={(v: any) => [`${v} ${chart.unit}`, chart.label]}
                />
                {chart.threshold_lines.map((th) => (
                  <ReferenceLine
                    key={th.label}
                    y={th.value}
                    stroke={th.label === 'Critical' ? '#d13438' : '#e2622f'}
                    strokeDasharray="4 3"
                    label={{ value: th.label, fill: '#e2622f', fontSize: 9, position: 'right' }}
                  />
                ))}
                <Line type="monotone" dataKey="v" stroke="#4fd1c5" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <div className="mt-2 border-t border-navy-700 pt-2 text-[10px] text-ink-400">
            {chart.source} · {chart.evidence_kind.replace(/_/g, ' ')}
          </div>
        </section>
      )}

      {/* ---------------- ORCA thinking (real agent execution) ---------------- */}
      {latest && (
        <section className="card p-4">
          <div className="label-xs mb-2.5">{t(lang, 'seeOrcaThinking')}</div>
          <div className="space-y-1.5">
            {latest.agent_results
              .filter((r) => r.status !== 'skipped')
              .map((r) => {
                const ok = r.status === 'completed';
                const Icon = ok ? Check : r.status === 'unavailable' ? CircleSlash : TriangleAlert;
                return (
                  <div key={r.agent} className="flex items-start gap-2.5">
                    <Icon
                      className={clsx(
                        'mt-0.5 h-3.5 w-3.5 shrink-0',
                        ok ? 'text-teal-400' : 'text-amber-400'
                      )}
                      aria-hidden
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline gap-2">
                        <span className="text-[12px]">{AGENT_LABEL[r.agent] ?? r.agent}</span>
                        {r.duration_ms !== null && (
                          <span className="font-mono text-[10px] text-ink-400">
                            {r.duration_ms.toFixed(0)} ms
                          </span>
                        )}
                      </div>
                      {r.summary && (
                        <div className="text-[11px] text-ink-400 leading-snug">{r.summary}</div>
                      )}
                    </div>
                  </div>
                );
              })}
          </div>
        </section>
      )}

      {/* ---------------- Evidence ---------------- */}
      {evidenceOpen && latest && (
        <section className="card p-4">
          <EvidencePanel lang={lang} evidence={latest.evidence} />
        </section>
      )}

      {whyOpen && latest && (
        <WhyModal lang={lang} response={latest} onClose={() => setWhyOpen(false)} />
      )}
    </div>
  );
}

function ThinkingList({ events }: { events: AgentEvent[] }) {
  const seen = new Map<string, AgentEvent>();
  for (const e of events) seen.set(e.agent, e);
  return (
    <div className="mt-3 space-y-1.5">
      {[...seen.values()].map((e) => {
        const done = e.status === 'completed';
        const Icon = done ? Check : e.status === 'running' ? Loader2 : Circle;
        return (
          <div key={e.agent} className="flex items-center gap-2 text-[11px]">
            <Icon
              className={clsx(
                'h-3 w-3 shrink-0',
                done ? 'text-teal-400' : 'text-sea-300',
                e.status === 'running' && 'animate-spin'
              )}
              aria-hidden
            />
            <span className={done ? 'text-ink-200' : 'text-ink-400'}>
              {AGENT_LABEL[e.agent] ?? e.agent}
            </span>
          </div>
        );
      })}
    </div>
  );
}
