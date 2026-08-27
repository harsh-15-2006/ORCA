'use client';

import { useEffect, useState } from 'react';
import { TriangleAlert, ShieldCheck } from 'lucide-react';
import { useSession } from '@/components/AppShell';
import { api, formatIST, RISK_COLOR } from '@/lib/api';
import { t } from '@/lib/i18n';

interface AlertItem {
  alert_id: string;
  title: string;
  area: string;
  severity: 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL';
  reason: string;
  valid_from: string;
  valid_to: string;
  source: string;
  updated_at: string;
  observed_value: number | null;
  unit: string | null;
  threshold_note: string;
}

export default function AlertsPage() {
  const { lang, place } = useSession();
  const [alerts, setAlerts] = useState<AlertItem[] | null>(null);
  const [note, setNote] = useState('');
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .alerts(place.latitude, place.longitude)
      .then((d) => {
        if (cancelled) return;
        setAlerts(d.alerts);
        setNote(d.note);
        setUnavailable(d.sources_unavailable ?? []);
      })
      .catch((e) => !cancelled && setError(e?.message ?? 'Could not load alerts.'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [place.latitude, place.longitude]);

  return (
    <div className="p-4 md:p-6 max-w-4xl mx-auto space-y-4">
      <div>
        <h1 className="text-lg font-semibold">{t(lang, 'alertsTitle')}</h1>
        <p className="text-xs text-ink-400">{place.name}</p>
      </div>

      {loading && <div className="card card-pad text-sm text-ink-400">{t(lang, 'loading')}</div>}
      {error && <div className="card card-pad text-sm text-risk-high">{error}</div>}

      {unavailable.length > 0 && (
        <div className="card card-pad border-amber-500/30">
          <p className="text-xs text-amber-400">
            Some sources could not be reached, so this list may be incomplete:{' '}
            {unavailable.join('; ')}
          </p>
        </div>
      )}

      {alerts && alerts.length === 0 && !loading && (
        <div className="card card-pad flex items-start gap-3">
          <ShieldCheck className="h-5 w-5 text-teal-400 shrink-0 mt-0.5" aria-hidden />
          <div>
            <p className="text-sm">{t(lang, 'noAlerts')}</p>
            <p className="text-[11px] text-ink-400 mt-1.5">
              An empty list means no threshold was crossed — it is not a statement that
              conditions are safe.
            </p>
          </div>
        </div>
      )}

      {alerts?.map((a) => (
        <article
          key={a.alert_id}
          className="card card-pad border-l-2"
          style={{ borderLeftColor: RISK_COLOR[a.severity] }}
        >
          <div className="flex items-start justify-between gap-3 mb-3">
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <TriangleAlert className="h-4 w-4 shrink-0" style={{ color: RISK_COLOR[a.severity] }} aria-hidden />
              {a.title}
            </h2>
            <span
              className="text-[11px] font-semibold px-2 py-0.5 rounded border"
              style={{
                color: RISK_COLOR[a.severity],
                borderColor: `${RISK_COLOR[a.severity]}66`,
                background: `${RISK_COLOR[a.severity]}14`,
              }}
            >
              {a.severity}
            </span>
          </div>

          <dl className="grid grid-cols-2 md:grid-cols-3 gap-3 text-xs">
            <Row label={t(lang, 'alertArea')} value={a.area} mono />
            <Row
              label={t(lang, 'alertValid')}
              value={`${formatIST(a.valid_from)} → ${formatIST(a.valid_to)}`}
            />
            <Row
              label="Peak value"
              value={a.observed_value !== null ? `${a.observed_value} ${a.unit ?? ''}` : '—'}
            />
          </dl>

          <p className="text-xs text-ink-200 mt-3">{a.reason}</p>

          <div className="mt-3 pt-2.5 border-t border-navy-700 space-y-1 text-[11px] text-ink-400">
            <div>{a.threshold_note}</div>
            <div>
              {t(lang, 'source')}: {a.source} · {t(lang, 'updated')} {formatIST(a.updated_at)}
            </div>
          </div>
        </article>
      ))}

      {note && (
        <p className="text-[11px] text-ink-400 leading-snug border-t border-navy-700 pt-3">{note}</p>
      )}
    </div>
  );
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <dt className="text-[10px] text-ink-400">{label}</dt>
      <dd className={mono ? 'font-mono text-ink-200' : 'text-ink-200'}>{value}</dd>
    </div>
  );
}
