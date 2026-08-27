'use client';

import { useEffect, useRef, useState } from 'react';
import { Send, PanelRightClose, PanelRightOpen } from 'lucide-react';
import clsx from 'clsx';
import { useSession } from '@/components/AppShell';
import MarineMap from '@/components/MarineMap';
import { AgentActivity, AssessmentCard, EvidencePanel } from '@/components/Panels';
import { streamChat, type AgentEvent, type OrcaResponse } from '@/lib/api';
import { EXAMPLE_QUERIES, t } from '@/lib/i18n';

interface Turn {
  id: string;
  question: string;
  response?: OrcaResponse;
  events: AgentEvent[];
  error?: string;
  running: boolean;
}

/**
 * The central ORCA workspace: conversation on the left, map in the middle,
 * agent activity and evidence on the right. The map, evidence, agents and
 * conversation are one workflow, not a chatbot with a map beside it.
 */
export default function AskPage() {
  const { lang, place, vessel, setPlace } = useSession();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [rightOpen, setRightOpen] = useState(true);
  const [tab, setTab] = useState<'agents' | 'evidence'>('agents');
  const convIdRef = useRef<string | undefined>(undefined);
  const scrollRef = useRef<HTMLDivElement>(null);

  const active = turns[turns.length - 1];
  const latestResponse = [...turns].reverse().find((x) => x.response)?.response;

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [turns]);

  // Keep the map centred on the location ORCA actually assessed.
  useEffect(() => {
    const loc = latestResponse?.understanding?.location;
    if (loc?.coordinate) {
      const { latitude, longitude } = loc.coordinate;
      if (
        Math.abs(latitude - place.latitude) > 0.01 ||
        Math.abs(longitude - place.longitude) > 0.01
      ) {
        setPlace({ name: loc.name, latitude, longitude });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latestResponse?.analysis_id]);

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

  return (
    <div className="h-full flex flex-col lg:flex-row min-h-0">
      {/* ---------- Conversation ---------- */}
      <section className="w-full lg:w-[380px] xl:w-[420px] shrink-0 flex flex-col border-b lg:border-b-0 lg:border-r border-navy-700 min-h-0 max-h-[55vh] lg:max-h-none">
        <div ref={scrollRef} className="flex-1 overflow-y-auto p-3 space-y-3 min-h-0">
          {turns.length === 0 && (
            <div className="space-y-3">
              <div className="card card-pad">
                <h1 className="text-sm font-semibold mb-1">{t(lang, 'navAsk')}</h1>
                <p className="text-xs text-ink-300 leading-snug">
                  Ask about sea safety, fishing areas, conditions or restricted zones. Every
                  answer shows the data behind it.
                </p>
              </div>
              <div>
                <div className="label-xs mb-1.5">{t(lang, 'examples')}</div>
                <div className="space-y-1.5">
                  {EXAMPLE_QUERIES[lang].map((ex) => (
                    <button
                      key={ex}
                      className="w-full text-left text-xs card px-2.5 py-2 hover:bg-navy-800 transition-colors"
                      onClick={() => ask(ex)}
                    >
                      {ex}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {turns.map((tn) => (
            <div key={tn.id} className="space-y-2">
              <div className="flex justify-end">
                <p className="max-w-[90%] rounded-lg bg-teal-600/20 border border-teal-500/30 px-3 py-2 text-sm">
                  {tn.question}
                </p>
              </div>

              {tn.running && !tn.response && (
                <div className="card card-pad">
                  <AgentActivity lang={lang} events={tn.events} running />
                </div>
              )}

              {tn.error && (
                <div className="card card-pad border-risk-high/40">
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
                    onShowEvidence={() => {
                      setTab('evidence');
                      setRightOpen(true);
                    }}
                  />
                  {tn.response.understanding?.needs_clarification && (
                    <div className="card card-pad text-xs text-ink-200">
                      {tn.response.understanding.clarification_question}
                    </div>
                  )}
                  <details className="card px-2.5 py-2">
                    <summary className="label-xs cursor-pointer">Full response text</summary>
                    <pre className="mt-2 whitespace-pre-wrap text-[11px] text-ink-200 font-sans leading-snug">
                      {tn.response.narrative}
                    </pre>
                    <div className="mt-1.5 text-[10px] text-ink-400">
                      Generated by: {tn.response.narrative_generated_by}
                    </div>
                  </details>
                </>
              )}
            </div>
          ))}
        </div>

        <form
          className="border-t border-navy-700 p-2.5 flex gap-2 shrink-0"
          onSubmit={(e) => {
            e.preventDefault();
            ask(input);
          }}
        >
          <input
            className="input"
            placeholder={t(lang, 'askPlaceholder')}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={busy}
            aria-label={t(lang, 'askPlaceholder')}
          />
          <button
            type="submit"
            className="btn btn-primary px-3 shrink-0"
            disabled={busy || !input.trim()}
            aria-label={t(lang, 'send')}
          >
            <Send className="h-4 w-4" aria-hidden />
          </button>
        </form>
      </section>

      {/* ---------- Map ---------- */}
      <section className="flex-1 relative min-h-[320px] min-w-0">
        <MarineMap
          lang={lang}
          center={place}
          layers={latestResponse?.map_layers ?? []}
          className="absolute inset-0"
          onPick={(lat, lon) =>
            setPlace({ name: `${lat.toFixed(3)}, ${lon.toFixed(3)}`, latitude: lat, longitude: lon })
          }
        />
        <button
          className="absolute top-3 right-14 btn py-1.5 px-2 text-xs z-10 hidden lg:inline-flex"
          onClick={() => setRightOpen((v) => !v)}
          aria-label={rightOpen ? 'Hide panel' : 'Show panel'}
        >
          {rightOpen ? (
            <PanelRightClose className="h-3.5 w-3.5" aria-hidden />
          ) : (
            <PanelRightOpen className="h-3.5 w-3.5" aria-hidden />
          )}
        </button>
      </section>

      {/* ---------- Agents / Evidence ---------- */}
      {rightOpen && (
        <section className="w-full lg:w-[330px] xl:w-[360px] shrink-0 border-t lg:border-t-0 lg:border-l border-navy-700 flex flex-col min-h-0 max-h-[45vh] lg:max-h-none">
          <div className="flex border-b border-navy-700 shrink-0" role="tablist">
            {(['agents', 'evidence'] as const).map((key) => (
              <button
                key={key}
                role="tab"
                aria-selected={tab === key}
                className={clsx(
                  'flex-1 px-3 py-2.5 text-xs font-medium border-b-2 transition-colors',
                  tab === key
                    ? 'border-teal-400 text-ink-100'
                    : 'border-transparent text-ink-400 hover:text-ink-200'
                )}
                onClick={() => setTab(key)}
              >
                {key === 'agents' ? t(lang, 'agentActivity') : t(lang, 'evidence')}
              </button>
            ))}
          </div>

          <div className="flex-1 overflow-y-auto p-3 min-h-0">
            {tab === 'agents' ? (
              <AgentActivity
                lang={lang}
                events={active?.events ?? []}
                results={latestResponse?.agent_results}
                running={!!active?.running}
              />
            ) : (
              <EvidencePanel lang={lang} evidence={latestResponse?.evidence ?? []} />
            )}
          </div>
        </section>
      )}
    </div>
  );
}
