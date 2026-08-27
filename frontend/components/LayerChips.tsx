'use client';

import clsx from 'clsx';
import { Waves, Wind, Leaf, Fish, ShieldAlert, Info } from 'lucide-react';
import { t, type Lang } from '@/lib/i18n';

export type LayerKey = 'waves' | 'wind' | 'chlorophyll' | 'pfz' | 'restricted';

export interface LayerState {
  key: LayerKey;
  label: string;
  Icon: React.ElementType;
  available: boolean;
  note?: string;
}

/**
 * Map layer selector, including the geofencing ("Restricted") layer.
 *
 * A layer whose data is not installed is shown DISABLED with the reason,
 * rather than hidden or — worse — drawn from invented geometry.
 */
export default function LayerChips({
  lang,
  active,
  onToggle,
  restrictedAvailable,
  restrictedNote,
  pfzAvailable,
  chlorophyllAvailable,
}: {
  lang: Lang;
  active: Set<LayerKey>;
  onToggle: (k: LayerKey) => void;
  restrictedAvailable: boolean;
  restrictedNote?: string;
  pfzAvailable: boolean;
  chlorophyllAvailable: boolean;
}) {
  const layers: LayerState[] = [
    { key: 'waves', label: t(lang, 'layerWaves'), Icon: Waves, available: true },
    { key: 'wind', label: t(lang, 'layerWind'), Icon: Wind, available: true },
    {
      key: 'chlorophyll',
      label: t(lang, 'layerChlorophyll'),
      Icon: Leaf,
      available: chlorophyllAvailable,
      note: chlorophyllAvailable ? undefined : 'Ask a fishing-potential question to load this layer',
    },
    {
      key: 'pfz',
      label: t(lang, 'layerPFZ'),
      Icon: Fish,
      available: pfzAvailable,
      note: pfzAvailable ? undefined : 'No fishing-potential result in this answer',
    },
    {
      key: 'restricted',
      label: t(lang, 'layerRestricted'),
      Icon: ShieldAlert,
      available: restrictedAvailable,
      note: restrictedNote,
    },
  ];

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {layers.map((l) => {
        const on = active.has(l.key);
        const { Icon } = l;
        return (
          <button
            key={l.key}
            onClick={() => l.available && onToggle(l.key)}
            disabled={!l.available}
            title={l.note ?? l.label}
            aria-pressed={on}
            className={clsx(
              'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] transition-colors',
              !l.available && 'opacity-40 cursor-not-allowed border-navy-700 text-ink-400',
              l.available && on && 'border-teal-500/60 bg-teal-500/15 text-teal-300',
              l.available && !on && 'border-navy-600 bg-navy-850 text-ink-300 hover:bg-navy-800'
            )}
          >
            <Icon className="h-3 w-3" aria-hidden />
            {l.label}
            {!l.available && <Info className="h-2.5 w-2.5" aria-hidden />}
          </button>
        );
      })}
    </div>
  );
}
