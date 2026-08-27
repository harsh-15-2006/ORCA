'use client';

import { useEffect, useRef, useState } from 'react';
import maplibregl, { Map as MLMap } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { Layers } from 'lucide-react';
import { API_BASE, RISK_COLOR, formatIST, type MapLayer } from '@/lib/api';
import { t, type Lang } from '@/lib/i18n';

/**
 * Dark marine base map.
 *
 * Built from a raster source rather than a vector style so ORCA has no
 * dependency on a keyed tile provider. Attribution is preserved.
 */
const BASE_STYLE: any = {
  version: 8,
  sources: {
    carto: {
      type: 'raster',
      tiles: [
        'https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png',
        'https://b.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png',
        'https://c.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png',
      ],
      tileSize: 256,
      attribution: '© OpenStreetMap contributors © CARTO',
    },
  },
  layers: [
    { id: 'bg', type: 'background', paint: { 'background-color': '#070d16' } },
    { id: 'carto', type: 'raster', source: 'carto', paint: { 'raster-opacity': 0.75 } },
  ],
};

interface Props {
  lang: Lang;
  center: { latitude: number; longitude: number };
  layers?: MapLayer[];
  className?: string;
  onPick?: (lat: number, lon: number) => void;
}

// Reference layers fetched on demand from the backend (with provenance).
const REFERENCE_LAYERS = [
  { id: 'india_eez', label: 'EEZ boundary', color: '#8a6ad9' },
  { id: 'india_coastline', label: 'Coastline', color: '#7d8590' },
];

export default function MarineMap({ lang, center, layers = [], className, onPick }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MLMap | null>(null);
  const [ready, setReady] = useState(false);
  const [visible, setVisible] = useState<Record<string, boolean>>({});
  const [panelOpen, setPanelOpen] = useState(false);
  const refCache = useRef<Record<string, any>>({});

  // --- init ---
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: BASE_STYLE,
      center: [center.longitude, center.latitude],
      zoom: 8,
      attributionControl: { compact: true },
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 120, unit: 'metric' }), 'bottom-left');
    map.on('load', () => setReady(true));
    if (onPick) {
      map.on('click', (e) => {
        // Ignore clicks that land on an interactive result feature.
        const hits = map.queryRenderedFeatures(e.point);
        if (hits.some((f) => String(f.layer.id).startsWith('orca-'))) return;
        onPick(e.lngLat.lat, e.lngLat.lng);
      });
    }
    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --- recentre ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    map.easeTo({ center: [center.longitude, center.latitude], duration: 700 });
  }, [center.latitude, center.longitude, ready]);

  // --- default visibility from the backend's own flags ---
  useEffect(() => {
    if (!layers.length) return;
    setVisible((prev) => {
      const next = { ...prev };
      for (const l of layers) if (!(l.layer_id in next)) next[l.layer_id] = l.visible_by_default;
      for (const r of REFERENCE_LAYERS) if (!(r.id in next)) next[r.id] = false;
      return next;
    });
  }, [layers]);

  // --- render result layers ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;

    // Remove previous ORCA layers/sources.
    for (const layer of map.getStyle().layers ?? []) {
      if (String(layer.id).startsWith('orca-')) {
        if (map.getLayer(layer.id)) map.removeLayer(layer.id);
      }
    }
    for (const src of Object.keys(map.getStyle().sources ?? {})) {
      if (src.startsWith('orca-') && map.getSource(src)) map.removeSource(src);
    }

    for (const layer of layers) {
      if (!visible[layer.layer_id]) continue;
      const gj = layer.geojson;
      if (!gj || (gj.type === 'FeatureCollection' && !(gj.features ?? []).length)) continue;

      const srcId = `orca-src-${layer.layer_id}`;
      map.addSource(srcId, { type: 'geojson', data: gj } as any);

      if (layer.layer_id === 'fishing_potential') {
        map.addLayer({
          id: `orca-${layer.layer_id}`,
          type: 'circle',
          source: srcId,
          paint: {
            'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 5, 11, 13],
            'circle-color': [
              'interpolate',
              ['linear'],
              ['get', 'score'],
              0, '#2b5d8a',
              35, '#3f8fa0',
              65, '#4fb3a5',
              85, '#7ddf64',
            ],
            'circle-opacity': 0.85,
            'circle-stroke-width': 1,
            'circle-stroke-color': '#0b1420',
          },
        });
      } else if (layer.layer_id === 'search_radius') {
        map.addLayer({
          id: `orca-${layer.layer_id}`,
          type: 'line',
          source: srcId,
          paint: { 'line-color': '#5ac8fa', 'line-width': 1.5, 'line-dasharray': [3, 2], 'line-opacity': 0.7 },
        });
      } else if (gj.type === 'Polygon' || gj.type === 'MultiPolygon') {
        map.addLayer({
          id: `orca-${layer.layer_id}`,
          type: 'line',
          source: srcId,
          paint: { 'line-color': (layer.style?.color as string) ?? '#5ac8fa', 'line-width': 1.5 },
        });
      } else {
        const color =
          layer.layer_id === 'assessment_point'
            ? RISK_COLOR[(gj.features?.[0]?.properties?.risk_level ?? 'LOW') as keyof typeof RISK_COLOR]
            : (layer.style?.color as string) ?? '#5ac8fa';
        map.addLayer({
          id: `orca-${layer.layer_id}`,
          type: 'circle',
          source: srcId,
          paint: {
            'circle-radius': (layer.style?.radius as number) ?? 7,
            'circle-color': color,
            'circle-stroke-width': 2,
            'circle-stroke-color': '#0b1420',
          },
        });
      }

      // Popups: only real values, never placeholder fields.
      map.on('click', `orca-${layer.layer_id}`, (e) => {
        const f = e.features?.[0];
        if (!f) return;
        const p: any = f.properties ?? {};
        const rows: string[] = [];
        if (p.score !== undefined)
          rows.push(`<div><b>Score</b><br/>${Number(p.score).toFixed(0)} / 100</div>`);
        if (p.risk_level) rows.push(`<div><b>Risk</b><br/>${p.risk_level}</div>`);
        if (p.distance_km !== undefined) rows.push(`<div><b>Distance</b><br/>${p.distance_km} km</div>`);
        let factorHtml = '';
        try {
          const factors = typeof p.factors === 'string' ? JSON.parse(p.factors) : p.factors;
          if (Array.isArray(factors)) {
            factorHtml = factors
              .filter((x: any) => x.value !== null && x.value !== undefined)
              .map(
                (x: any) =>
                  `<div style="display:flex;justify-content:space-between;gap:12px"><span style="color:#94a3b8">${x.label}</span><span>${Number(
                    x.value
                  ).toFixed(3)} ${x.unit ?? ''}</span></div>`
              )
              .join('');
          }
        } catch {}
        const html = `
          <div style="min-width:210px">
            <div style="font-weight:600;margin-bottom:6px">${layer.label}</div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px">${rows.join('')}</div>
            ${factorHtml ? `<div style="border-top:1px solid #263a51;padding-top:6px;margin-bottom:6px">${factorHtml}</div>` : ''}
            <div style="color:#6b7c93;font-size:10px;border-top:1px solid #263a51;padding-top:6px">
              ${layer.source}${layer.timestamp ? `<br/>${formatIST(layer.timestamp)}` : ''}
              ${layer.attribution ? `<br/><i>${layer.attribution}</i>` : ''}
            </div>
          </div>`;
        new maplibregl.Popup({ closeButton: true }).setLngLat(e.lngLat).setHTML(html).addTo(map);
      });
      map.on('mouseenter', `orca-${layer.layer_id}`, () => (map.getCanvas().style.cursor = 'pointer'));
      map.on('mouseleave', `orca-${layer.layer_id}`, () => (map.getCanvas().style.cursor = ''));
    }
  }, [layers, visible, ready]);

  // --- reference layers, fetched lazily with provenance ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    for (const ref of REFERENCE_LAYERS) {
      const on = visible[ref.id];
      const srcId = `ref-src-${ref.id}`;
      const layerId = `ref-${ref.id}`;
      if (!on) {
        if (map.getLayer(layerId)) map.removeLayer(layerId);
        if (map.getSource(srcId)) map.removeSource(srcId);
        continue;
      }
      if (map.getLayer(layerId)) continue;

      const draw = (geojson: any) => {
        if (!mapRef.current || map.getSource(srcId)) return;
        map.addSource(srcId, { type: 'geojson', data: geojson } as any);
        map.addLayer({
          id: layerId,
          type: 'line',
          source: srcId,
          paint: { 'line-color': ref.color, 'line-width': 1.2, 'line-opacity': 0.8 },
        });
      };

      if (refCache.current[ref.id]) draw(refCache.current[ref.id]);
      else {
        fetch(`${API_BASE}/api/gis/${ref.id}`)
          .then((r) => (r.ok ? r.json() : null))
          .then((d) => {
            if (!d?.geojson) return;
            refCache.current[ref.id] = d.geojson;
            draw(d.geojson);
          })
          .catch(() => {});
      }
    }
  }, [visible, ready]);

  const toggles = [
    ...layers.map((l) => ({ id: l.layer_id, label: l.label, source: l.source })),
    ...REFERENCE_LAYERS.map((r) => ({ id: r.id, label: r.label, source: 'Static reference layer' })),
  ];
  const legendLayer = layers.find((l) => visible[l.layer_id] && l.legend?.length);

  return (
    <div className={`relative ${className ?? ''}`}>
      <div ref={containerRef} className="absolute inset-0" />

      <button
        className="absolute top-3 left-3 btn py-1.5 px-2.5 text-xs z-10"
        onClick={() => setPanelOpen((v) => !v)}
        aria-expanded={panelOpen}
      >
        <Layers className="h-3.5 w-3.5" aria-hidden />
        {t(lang, 'layers')}
      </button>

      {panelOpen && (
        <div className="absolute top-14 left-3 z-10 card p-3 w-64 max-h-[60%] overflow-y-auto shadow-xl">
          <div className="label-xs mb-2">{t(lang, 'layers')}</div>
          {toggles.length === 0 && <div className="text-xs text-ink-400">—</div>}
          {toggles.map((tg) => (
            <label key={tg.id} className="flex items-start gap-2 py-1.5 cursor-pointer">
              <input
                type="checkbox"
                className="mt-0.5 accent-teal-500"
                checked={!!visible[tg.id]}
                onChange={(e) => setVisible((v) => ({ ...v, [tg.id]: e.target.checked }))}
              />
              <span className="text-xs leading-tight">
                <span className="block">{tg.label}</span>
                <span className="block text-[10px] text-ink-400">{tg.source}</span>
              </span>
            </label>
          ))}
        </div>
      )}

      {legendLayer && (
        <div className="absolute bottom-8 right-3 z-10 card p-2.5 text-[11px] shadow-xl">
          <div className="label-xs mb-1.5">{t(lang, 'legend')}</div>
          {legendLayer.legend.map((item) => (
            <div key={item.label} className="flex items-center gap-2 py-0.5">
              <span
                className="inline-block h-2.5 w-2.5 rounded-full"
                style={{ background: item.color }}
                aria-hidden
              />
              <span className="text-ink-200">{item.label}</span>
            </div>
          ))}
          {legendLayer.attribution && (
            <div className="mt-1.5 pt-1.5 border-t border-navy-700 text-[10px] text-ink-400 max-w-[190px]">
              {legendLayer.attribution}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
