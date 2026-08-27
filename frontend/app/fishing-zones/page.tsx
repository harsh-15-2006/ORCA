'use client';

import { useEffect, useState } from 'react';
import { Info } from 'lucide-react';
import { useSession } from '@/components/AppShell';
import MarineMap from '@/components/MarineMap';
import { api, type FishingPotentialResult, type MapLayer } from '@/lib/api';
import { t } from '@/lib/i18n';

const RADII = [15, 30, 50, 80];

export default function FishingZonesPage() {
  const { lang, place } = useSession();
  const [radius, setRadius] = useState(30);
  const [result, setResult] = useState<FishingPotentialResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .fishingZones(place.latitude, place.longitude, radius)
      .then((r) => !cancelled && setResult(r))
      .catch((e) => !cancelled && setError(e?.message ?? 'Could not compute the indicator.'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [place.latitude, place.longitude, radius]);

  // Build a map layer from the scored cells.
  const layers: MapLayer[] = [];
  if (result?.sufficient_data) {
    layers.push({
      layer_id: 'fishing_potential',
      label: t(lang, 'fishingPotential'),
      geometry_type: 'FeatureCollection',
      geojson: {
        type: 'FeatureCollection',
        features: result.cells
          .filter((c) => c.score !== null)
          .map((c) => ({
            type: 'Feature',
            geometry: { type: 'Point', coordinates: [c.coordinate.longitude, c.coordinate.latitude] },
            properties: {
              score: c.score,
              band: c.band,
              distance_km: Math.round(c.distance_km ?? 0),
              factors: c.factors.map((f) => ({
                label: f.label,
                value: f.observed_value,
                unit: f.unit,
              })),
            },
          })),
      },
      style: { kind: 'graduated' },
      legend: [
        { label: 'Lower (0-35)', color: '#2b5d8a' },
        { label: 'Moderate (35-65)', color: '#4fb3a5' },
        { label: 'Higher (65-100)', color: '#7ddf64' },
      ],
      source: 'ORCA-derived from NOAA CoastWatch SST and chlorophyll-a',
      evidence_kind: 'orca_derived',
      timestamp: null,
      attribution: t(lang, 'orcaDerived'),
      visible_by_default: true,
    });
  }

  return (
    <div className="h-full flex flex-col lg:flex-row min-h-0">
      <section className="w-full lg:w-[380px] shrink-0 overflow-y-auto border-b lg:border-b-0 lg:border-r border-navy-700 p-4 space-y-4 max-h-[50vh] lg:max-h-none">
        <div>
          <h1 className="text-lg font-semibold">{t(lang, 'navFishing')}</h1>
          <p className="text-xs text-ink-400">{place.name}</p>
        </div>

        <div>
          <div className="label-xs mb-1.5">Search radius</div>
          <div className="flex gap-1.5">
            {RADII.map((r) => (
              <button
                key={r}
                className={`btn py-1 px-2.5 text-xs ${radius === r ? 'btn-primary' : ''}`}
                onClick={() => setRadius(r)}
              >
                {r} km
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-md border border-teal-500/25 bg-teal-500/5 p-2.5 flex gap-2">
          <Info className="h-3.5 w-3.5 text-teal-400 shrink-0 mt-0.5" aria-hidden />
          <p className="text-[11px] text-ink-300 leading-snug">{t(lang, 'orcaDerived')}</p>
        </div>

        {loading && <div className="text-sm text-ink-400">{t(lang, 'loading')}</div>}
        {error && <div className="text-sm text-risk-high">{error}</div>}

        {result && !result.sufficient_data && (
          <div className="card card-pad border-amber-500/30">
            <div className="text-sm text-amber-400 mb-1">{t(lang, 'insufficientData')}</div>
            <p className="text-[11px] text-ink-300 leading-snug">{result.insufficient_reason}</p>
          </div>
        )}

        {result?.sufficient_data && (
          <div>
            <div className="label-xs mb-1.5">
              Ranked areas ({result.ranked.length} scored of {result.cells.length})
            </div>
            <div className="space-y-1.5">
              {result.ranked.slice(0, 10).map((c, i) => (
                <div key={i} className="card px-2.5 py-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-mono text-ink-300">
                      {c.coordinate.latitude.toFixed(3)}, {c.coordinate.longitude.toFixed(3)}
                    </span>
                    <span className="text-sm font-semibold text-teal-400">
                      {c.score?.toFixed(0)}
                      <span className="text-[10px] text-ink-400">/100</span>
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5">
                    {c.factors.map((f) => (
                      <span key={f.key} className="text-[10px] text-ink-400">
                        {f.label}:{' '}
                        <span className="text-ink-300">
                          {f.observed_value !== null ? f.observed_value.toFixed(3) : '—'} {f.unit ?? ''}
                        </span>
                      </span>
                    ))}
                  </div>
                  <div className="text-[10px] text-ink-400 mt-0.5">
                    {c.distance_km?.toFixed(0)} km away
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {result?.limitations && result.limitations.length > 0 && (
          <div className="border-t border-navy-700 pt-3">
            <div className="label-xs mb-1.5">{t(lang, 'whatOrcaDoesntKnow')}</div>
            <ul className="space-y-1">
              {result.limitations.map((l, i) => (
                <li key={i} className="text-[11px] text-ink-400 leading-snug">
                  • {l}
                </li>
              ))}
            </ul>
          </div>
        )}

        {result && (
          <p className="text-[10px] text-ink-400 leading-snug border-t border-navy-700 pt-3">
            {result.methodology_note}
          </p>
        )}
      </section>

      <section className="flex-1 relative min-h-[320px]">
        <MarineMap lang={lang} center={place} layers={layers} className="absolute inset-0" />
      </section>
    </div>
  );
}
