// Beaufort and WMO Douglas classification, mirroring the backend bands so the
// UI never invents its own descriptive wording.

const BEAUFORT_UPPER_KMH = [1, 5, 11, 19, 28, 38, 49, 61, 74, 88, 102, 117];
const BEAUFORT_LABEL = [
  'Calm', 'Light air', 'Light breeze', 'Gentle breeze', 'Moderate breeze',
  'Fresh breeze', 'Strong breeze', 'Near gale', 'Gale', 'Strong gale',
  'Storm', 'Violent storm', 'Hurricane force',
];

export function beaufortLabel(kmh: number): string {
  for (let i = 0; i < BEAUFORT_UPPER_KMH.length; i++) {
    if (kmh < BEAUFORT_UPPER_KMH[i]) return `Beaufort ${i} · ${BEAUFORT_LABEL[i]}`;
  }
  return `Beaufort 12 · ${BEAUFORT_LABEL[12]}`;
}

const DOUGLAS_UPPER_M = [0.0, 0.1, 0.5, 1.25, 2.5, 4.0, 6.0, 9.0, 14.0];
const DOUGLAS_LABEL = [
  'Calm (glassy)', 'Calm (rippled)', 'Smooth', 'Slight', 'Moderate',
  'Rough', 'Very rough', 'High', 'Very high', 'Phenomenal',
];

export function douglasLabel(m: number): string {
  if (m <= 0) return `Sea state 0 · ${DOUGLAS_LABEL[0]}`;
  for (let i = 0; i < DOUGLAS_UPPER_M.length; i++) {
    if (m <= DOUGLAS_UPPER_M[i]) return `Sea state ${i} · ${DOUGLAS_LABEL[i]}`;
  }
  return `Sea state 9 · ${DOUGLAS_LABEL[9]}`;
}
