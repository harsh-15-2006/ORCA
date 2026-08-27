// UI string localisation for English, Tamil and Hindi.
//
// Only INTERFACE LABELS are translated here. Data values, units, coordinates,
// dataset identifiers and source names are never translated - they come from
// the backend exactly as measured.

export type Lang = 'en' | 'ta' | 'hi';

export const LANGUAGES: { code: Lang; label: string; native: string }[] = [
  { code: 'en', label: 'English', native: 'English' },
  { code: 'ta', label: 'Tamil', native: 'தமிழ்' },
  { code: 'hi', label: 'Hindi', native: 'हिन्दी' },
];

type Dict = Record<string, string>;

const en: Dict = {
  brand: 'ORCA',
  brandSub: 'Marine Intelligence',
  navHome: 'Home',
  navAsk: 'Ask ORCA',
  navFishing: 'Fishing Zones',
  navConditions: 'Sea Conditions',
  navAlerts: 'Safety Alerts',
  navSources: 'Data Sources',
  navProfile: 'Profile',

  currentConditions: 'Current conditions',
  wind: 'Wind',
  waves: 'Waves',
  weather: 'Weather',
  risk: 'Risk',
  confidence: 'Data confidence',
  updated: 'Updated',
  sources: 'Sources',
  source: 'Source',
  evidence: 'Evidence',
  agentActivity: 'Agent activity',
  viewReasoning: 'View evidence',
  why: 'Why',
  whatOrcaDoesntKnow: 'What ORCA does not know',
  recommendedAction: 'Recommended action',

  quickActions: 'Quick actions',
  checkSeaSafety: 'Check sea safety',
  findFishingAreas: 'Find fishing areas',
  viewNearbyAlerts: 'View nearby alerts',
  checkSeaConditions: 'Check sea conditions',
  askAQuestion: 'Ask a question',

  askPlaceholder: 'Ask ORCA…',
  send: 'Send',
  examples: 'Try asking',
  thinking: 'ORCA is analysing your question',
  location: 'Location',
  language: 'Language',
  vessel: 'Vessel',
  smallTraditional: 'Small / traditional craft',
  mechanized: 'Mechanized vessel',

  riskLOW: 'LOW',
  riskMODERATE: 'MODERATE',
  riskHIGH: 'HIGH',
  riskCRITICAL: 'CRITICAL',

  alertsTitle: 'Safety alerts',
  noAlerts: 'No alerts. No forecast value crossed ORCA’s configured thresholds in this window.',
  alertArea: 'Area',
  alertValid: 'Valid',
  alertSeverity: 'Severity',
  alertReason: 'Reason',

  sourcesTitle: 'Data sources',
  sourcesIntro:
    'Every source below was tested with a real request before being integrated. Status reflects what the live endpoint actually returned.',
  verified: 'Verified working',
  verifiedLimits: 'Verified, with limitations',
  notVerified: 'Not verified — credentials required',
  notIntegrated: 'Not integrated',
  licence: 'Licence',
  attribution: 'Attribution',

  layers: 'Layers',
  legend: 'Legend',
  fishingPotential: 'Fishing potential',
  insufficientData: 'Insufficient data',
  orcaDerived: 'ORCA-derived indicator — not an official government advisory',
  demoData: 'DEMO DATA',
  loading: 'Loading…',
  unavailable: 'Unavailable',
  retry: 'Retry',
  selectLocation: 'Select a location',
  noLocationYet: 'Choose a location to see conditions.',
  disclaimer:
    'ORCA is a decision-support prototype and does not issue official advisories. Always follow the Indian Coast Guard, IMD and your State Fisheries Department.',
};

const ta: Dict = {
  brand: 'ORCA',
  brandSub: 'கடல் நுண்ணறிவு',
  navHome: 'முகப்பு',
  navAsk: 'ORCA-விடம் கேளுங்கள்',
  navFishing: 'மீன்பிடி மண்டலங்கள்',
  navConditions: 'கடல் நிலைமைகள்',
  navAlerts: 'பாதுகாப்பு எச்சரிக்கைகள்',
  navSources: 'தரவு ஆதாரங்கள்',
  navProfile: 'சுயவிவரம்',

  currentConditions: 'தற்போதைய நிலைமைகள்',
  wind: 'காற்று',
  waves: 'அலைகள்',
  weather: 'வானிலை',
  risk: 'ஆபத்து',
  confidence: 'தரவு நம்பகத்தன்மை',
  updated: 'புதுப்பிக்கப்பட்டது',
  sources: 'ஆதாரங்கள்',
  source: 'ஆதாரம்',
  evidence: 'சான்று',
  agentActivity: 'முகவர் செயல்பாடு',
  viewReasoning: 'சான்றுகளைப் பார்க்க',
  why: 'ஏன்',
  whatOrcaDoesntKnow: 'ORCA-க்கு தெரியாதவை',
  recommendedAction: 'பரிந்துரைக்கப்பட்ட நடவடிக்கை',

  quickActions: 'விரைவு நடவடிக்கைகள்',
  checkSeaSafety: 'கடல் பாதுகாப்பைச் சரிபார்க்க',
  findFishingAreas: 'மீன்பிடி பகுதிகளைக் கண்டறிய',
  viewNearbyAlerts: 'அருகிலுள்ள எச்சரிக்கைகள்',
  checkSeaConditions: 'கடல் நிலைமைகளைச் சரிபார்க்க',
  askAQuestion: 'ஒரு கேள்வி கேளுங்கள்',

  askPlaceholder: 'ORCA-விடம் கேளுங்கள்…',
  send: 'அனுப்பு',
  examples: 'இதைக் கேட்டுப் பாருங்கள்',
  thinking: 'ORCA உங்கள் கேள்வியை ஆய்வு செய்கிறது',
  location: 'இடம்',
  language: 'மொழி',
  vessel: 'படகு',
  smallTraditional: 'சிறிய / பாரம்பரிய படகு',
  mechanized: 'இயந்திரப் படகு',

  riskLOW: 'குறைவு',
  riskMODERATE: 'மிதமான',
  riskHIGH: 'அதிகம்',
  riskCRITICAL: 'மிக அதிகம்',

  alertsTitle: 'பாதுகாப்பு எச்சரிக்கைகள்',
  noAlerts: 'எச்சரிக்கைகள் இல்லை. இந்த காலப்பகுதியில் எந்த முன்னறிவிப்பு மதிப்பும் ORCA-வின் வரம்புகளைத் தாண்டவில்லை.',
  alertArea: 'பகுதி',
  alertValid: 'செல்லுபடியாகும்',
  alertSeverity: 'தீவிரம்',
  alertReason: 'காரணம்',

  sourcesTitle: 'தரவு ஆதாரங்கள்',
  sourcesIntro:
    'கீழே உள்ள ஒவ்வொரு ஆதாரமும் ஒருங்கிணைக்கப்படுவதற்கு முன் உண்மையான கோரிக்கையுடன் சோதிக்கப்பட்டது.',
  verified: 'சரிபார்க்கப்பட்டது',
  verifiedLimits: 'சரிபார்க்கப்பட்டது, வரம்புகளுடன்',
  notVerified: 'சரிபார்க்கப்படவில்லை — சான்றுகள் தேவை',
  notIntegrated: 'ஒருங்கிணைக்கப்படவில்லை',
  licence: 'உரிமம்',
  attribution: 'பட்டியல்',

  layers: 'அடுக்குகள்',
  legend: 'விளக்கம்',
  fishingPotential: 'மீன்பிடி சாத்தியம்',
  insufficientData: 'போதிய தரவு இல்லை',
  orcaDerived: 'ORCA-பெறப்பட்ட குறியீடு — அரசாங்க ஆலோசனை அல்ல',
  demoData: 'மாதிரி தரவு',
  loading: 'ஏற்றுகிறது…',
  unavailable: 'கிடைக்கவில்லை',
  retry: 'மீண்டும் முயற்சி',
  selectLocation: 'ஒரு இடத்தைத் தேர்ந்தெடுக்கவும்',
  noLocationYet: 'நிலைமைகளைப் பார்க்க ஒரு இடத்தைத் தேர்ந்தெடுக்கவும்.',
  disclaimer:
    'ORCA ஒரு முடிவெடுக்க உதவும் முன்மாதிரி; இது அதிகாரப்பூர்வ ஆலோசனைகளை வழங்காது. இந்திய கடலோரக் காவல்படை, IMD மற்றும் உங்கள் மாநில மீன்வளத் துறையின் அறிவுறுத்தல்களைப் பின்பற்றவும்.',
};

const hi: Dict = {
  brand: 'ORCA',
  brandSub: 'समुद्री इंटेलिजेंस',
  navHome: 'होम',
  navAsk: 'ORCA से पूछें',
  navFishing: 'मत्स्य क्षेत्र',
  navConditions: 'समुद्री स्थितियाँ',
  navAlerts: 'सुरक्षा चेतावनियाँ',
  navSources: 'डेटा स्रोत',
  navProfile: 'प्रोफ़ाइल',

  currentConditions: 'वर्तमान स्थितियाँ',
  wind: 'हवा',
  waves: 'लहरें',
  weather: 'मौसम',
  risk: 'जोखिम',
  confidence: 'डेटा विश्वसनीयता',
  updated: 'अद्यतन',
  sources: 'स्रोत',
  source: 'स्रोत',
  evidence: 'साक्ष्य',
  agentActivity: 'एजेंट गतिविधि',
  viewReasoning: 'साक्ष्य देखें',
  why: 'क्यों',
  whatOrcaDoesntKnow: 'ORCA क्या नहीं जानता',
  recommendedAction: 'अनुशंसित कार्रवाई',

  quickActions: 'त्वरित कार्रवाई',
  checkSeaSafety: 'समुद्री सुरक्षा जाँचें',
  findFishingAreas: 'मत्स्य क्षेत्र खोजें',
  viewNearbyAlerts: 'निकटवर्ती चेतावनियाँ',
  checkSeaConditions: 'समुद्री स्थितियाँ जाँचें',
  askAQuestion: 'प्रश्न पूछें',

  askPlaceholder: 'ORCA से पूछें…',
  send: 'भेजें',
  examples: 'यह पूछकर देखें',
  thinking: 'ORCA आपके प्रश्न का विश्लेषण कर रहा है',
  location: 'स्थान',
  language: 'भाषा',
  vessel: 'नाव',
  smallTraditional: 'छोटी / पारंपरिक नाव',
  mechanized: 'मशीनी नाव',

  riskLOW: 'कम',
  riskMODERATE: 'मध्यम',
  riskHIGH: 'उच्च',
  riskCRITICAL: 'गंभीर',

  alertsTitle: 'सुरक्षा चेतावनियाँ',
  noAlerts: 'कोई चेतावनी नहीं। इस अवधि में कोई भी पूर्वानुमान मान ORCA की सीमा से अधिक नहीं हुआ।',
  alertArea: 'क्षेत्र',
  alertValid: 'वैध',
  alertSeverity: 'गंभीरता',
  alertReason: 'कारण',

  sourcesTitle: 'डेटा स्रोत',
  sourcesIntro:
    'नीचे दिए गए प्रत्येक स्रोत को एकीकृत करने से पहले वास्तविक अनुरोध से परखा गया था।',
  verified: 'सत्यापित',
  verifiedLimits: 'सत्यापित, सीमाओं सहित',
  notVerified: 'सत्यापित नहीं — क्रेडेंशियल आवश्यक',
  notIntegrated: 'एकीकृत नहीं',
  licence: 'लाइसेंस',
  attribution: 'श्रेय',

  layers: 'परतें',
  legend: 'संकेत',
  fishingPotential: 'मत्स्य संभाव्यता',
  insufficientData: 'अपर्याप्त डेटा',
  orcaDerived: 'ORCA-व्युत्पन्न संकेतक — सरकारी सलाह नहीं',
  demoData: 'डेमो डेटा',
  loading: 'लोड हो रहा है…',
  unavailable: 'अनुपलब्ध',
  retry: 'पुनः प्रयास',
  selectLocation: 'स्थान चुनें',
  noLocationYet: 'स्थितियाँ देखने के लिए स्थान चुनें।',
  disclaimer:
    'ORCA एक निर्णय-सहायक प्रोटोटाइप है और आधिकारिक सलाह जारी नहीं करता। हमेशा भारतीय तटरक्षक बल, IMD और अपने राज्य मत्स्य विभाग के निर्देशों का पालन करें।',
};

const DICTS: Record<Lang, Dict> = { en, ta, hi };

export function t(lang: Lang, key: string): string {
  return DICTS[lang][key] ?? DICTS.en[key] ?? key;
}

export const EXAMPLE_QUERIES: Record<Lang, string[]> = {
  en: [
    'Is it safe to fish near Chennai tomorrow morning?',
    'Find potential fishing areas within 30 km of Chennai',
    'Show me areas near Rameswaram that should be avoided',
    'Are there any restricted marine zones near Thoothukudi?',
  ],
  ta: [
    'இன்று சென்னைக்கு அருகில் மீன்பிடிக்க பாதுகாப்பான பகுதி எது?',
    'நாளை காலை நாகப்பட்டினம் கடல் நிலை என்ன?',
    'இராமேஸ்வரம் அருகில் தவிர்க்க வேண்டிய பகுதிகள்',
  ],
  hi: [
    'क्या कल सुबह चेन्नई के पास मछली पकड़ना सुरक्षित है?',
    'रामेश्वरम के पास ऊँची लहरें दिखाओ',
    'थूथुकुडी के पास प्रतिबंधित समुद्री क्षेत्र',
  ],
};
