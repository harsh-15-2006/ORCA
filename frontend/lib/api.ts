// Typed client for the ORCA backend.
//
// The browser talks ONLY to this backend. No upstream provider key is ever
// present in frontend code or in a network request from the browser.

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE || 'http://127.0.0.1:8000';

export type Lang = 'en' | 'ta' | 'hi';
export type RiskLevel = 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL';
export type AgentStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'unavailable';

export interface Coordinate {
  latitude: number;
  longitude: number;
}

export interface RiskFactor {
  key: string;
  label: string;
  score: number;
  weight: number;
  weighted_contribution: number;
  observed_value: number | null;
  unit: string | null;
  basis: string;
  threshold_value: number | null;
  threshold_label: string | null;
  band: RiskLevel | null;
}

export interface ConfidenceBreakdown {
  availability: number;
  completeness: number;
  freshness: number;
  temporal_relevance: number;
  spatial_relevance: number;
  agreement: number;
  overall: number;
  caps_applied: string[];
  notes: string[];
}

export interface RiskAssessment {
  risk_level: RiskLevel;
  score: number;
  confidence: ConfidenceBreakdown;
  factors: RiskFactor[];
  warnings: string[];
  limitations: string[];
  vessel_class: string;
  coordinate: Coordinate;
  valid_time: string | null;
  overrides_applied: string[];
  computed_by: string;
}

export interface MapLayer {
  layer_id: string;
  label: string;
  geometry_type: string;
  geojson: any;
  style: Record<string, any>;
  legend: { label: string; color: string }[];
  source: string;
  evidence_kind: string;
  timestamp: string | null;
  attribution: string | null;
  visible_by_default: boolean;
}

export interface ChartSeries {
  chart_id: string;
  label: string;
  unit: string;
  series: { time: string; value: number | null }[];
  source: string;
  evidence_kind: string;
  threshold_lines: { label: string; value: number }[];
}

export interface EvidenceCard {
  title: string;
  source_name: string;
  evidence_kind: string;
  retrieved_at: string;
  valid_time: string | null;
  variable: string | null;
  value_text: string | null;
  coordinate: Coordinate | null;
  dataset_id: string | null;
  attribution: string | null;
  limitations: string[];
}

export interface AgentResult {
  agent: string;
  status: AgentStatus;
  duration_ms: number | null;
  summary: string;
  detail_lines: string[];
  sources: { source_id: string; source_name: string; available: boolean; detail: string | null }[];
  error: string | null;
}

export interface FishingCell {
  coordinate: Coordinate;
  score: number | null;
  band: string;
  factors: { key: string; label: string; score: number; observed_value: number | null; unit: string | null }[];
  risk_level: RiskLevel | null;
  distance_km: number | null;
  excluded_reason: string | null;
}

export interface FishingPotentialResult {
  label: string;
  is_official_advisory: false;
  sufficient_data: boolean;
  insufficient_reason: string | null;
  cells: FishingCell[];
  ranked: FishingCell[];
  valid_data_fraction: number | null;
  methodology_note: string;
  limitations: string[];
}

export interface AssessmentSummary {
  headline: string;
  risk_level: RiskLevel | null;
  why: { label: string; value: string; basis: string }[];
  action: string | null;
  unknowns: string[];
}

export interface OrcaResponse {
  analysis_id: string;
  conversation_id: string;
  language: Lang;
  understanding: any;
  summary: AssessmentSummary;
  narrative: string;
  narrative_generated_by: 'llm' | 'template';
  risk: RiskAssessment | null;
  fishing_potential: FishingPotentialResult | null;
  geospatial: any;
  map_layers: MapLayer[];
  charts: ChartSeries[];
  evidence: EvidenceCard[];
  agent_results: AgentResult[];
  sources_used: { source_id: string; source_name: string; available: boolean }[];
  data_mode: string;
  disclaimer: string;
  generated_at: string;
}

export interface AgentEvent {
  agent: string;
  status: AgentStatus;
  summary: string | null;
  source: string | null;
  duration_ms: number | null;
  detail_lines: string[];
  at: string;
}

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { cache: 'no-store' });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      /* keep the status-only message */
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  health: () => getJSON<any>('/api/health'),
  sources: () => getJSON<any>('/api/sources'),
  alerts: (lat: number, lon: number) =>
    getJSON<any>(`/api/alerts?lat=${lat}&lon=${lon}`),
  weather: (lat: number, lon: number) =>
    getJSON<any>(`/api/marine/weather?lat=${lat}&lon=${lon}`),
  ocean: (lat: number, lon: number) =>
    getJSON<any>(`/api/marine/ocean?lat=${lat}&lon=${lon}`),
  fishingZones: (lat: number, lon: number, radiusKm = 30) =>
    getJSON<FishingPotentialResult>(
      `/api/marine/fishing-zones?lat=${lat}&lon=${lon}&radius_km=${radiusKm}`
    ),
  geospatial: (lat: number, lon: number) =>
    getJSON<any>(`/api/geospatial/check?lat=${lat}&lon=${lon}`),
  gisLayer: (layerId: string) => getJSON<any>(`/api/gis/${layerId}`),
  locationSearch: (q: string) =>
    getJSON<any>(`/api/location/search?q=${encodeURIComponent(q)}`),
  plan: (q: string) => getJSON<any>(`/api/query/plan?q=${encodeURIComponent(q)}`),

  chat: async (
    message: string,
    opts: { conversationId?: string; language?: Lang; vesselClass?: string } = {}
  ): Promise<OrcaResponse> => {
    const res = await fetch(`${API_BASE}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message,
        conversation_id: opts.conversationId,
        language: opts.language,
        vessel_class: opts.vesselClass,
      }),
    });
    if (!res.ok) throw new Error(`Request failed (HTTP ${res.status})`);
    return res.json();
  },
};

/**
 * Stream agent events as they genuinely happen, then the final response.
 * Every event corresponds to a real backend action.
 */
export async function streamChat(
  message: string,
  opts: {
    conversationId?: string;
    language?: Lang;
    vesselClass?: string;
    onEvent?: (e: AgentEvent) => void;
    onResult?: (r: OrcaResponse) => void;
    onError?: (msg: string) => void;
    signal?: AbortSignal;
  } = {}
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message,
      conversation_id: opts.conversationId,
      language: opts.language,
      vessel_class: opts.vesselClass,
    }),
    signal: opts.signal,
  });

  if (!res.ok || !res.body) {
    opts.onError?.(`Request failed (HTTP ${res.status})`);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const chunks = buffer.split('\n\n');
    buffer = chunks.pop() ?? '';
    for (const chunk of chunks) {
      const line = chunk.trim();
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trim();
      if (!payload) continue;
      try {
        const obj = JSON.parse(payload);
        if (obj.type === 'agent_event') opts.onEvent?.(obj.event as AgentEvent);
        else if (obj.type === 'result') opts.onResult?.(obj.response as OrcaResponse);
        else if (obj.type === 'error') opts.onError?.(obj.message ?? 'Unknown error');
      } catch {
        /* ignore a partial frame */
      }
    }
  }
}

export const RISK_COLOR: Record<RiskLevel, string> = {
  LOW: '#1f9d76',
  MODERATE: '#d9a400',
  HIGH: '#e2622f',
  CRITICAL: '#d13438',
};

export function formatIST(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return (
    d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }) + ' IST'
  );
}
