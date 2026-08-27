'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useState, createContext, useContext } from 'react';
import clsx from 'clsx';
import {
  Home,
  MessageSquare,
  Fish,
  Waves,
  TriangleAlert,
  Database,
  Menu,
  X,
  Anchor,
} from 'lucide-react';
import { LANGUAGES, type Lang, t } from '@/lib/i18n';
import { api } from '@/lib/api';

// ---------------------------------------------------------------------------
// Session preferences (language + location + vessel) shared across pages
// ---------------------------------------------------------------------------

export interface Session {
  lang: Lang;
  setLang: (l: Lang) => void;
  place: { name: string; latitude: number; longitude: number };
  setPlace: (p: { name: string; latitude: number; longitude: number }) => void;
  vessel: string;
  setVessel: (v: string) => void;
  dataMode: string;
}

const SessionCtx = createContext<Session | null>(null);

export function useSession(): Session {
  const ctx = useContext(SessionCtx);
  if (!ctx) throw new Error('useSession must be used inside AppShell');
  return ctx;
}

// A neutral default: the brief says not to assume the user is in one city, so
// this is presented as a selectable default, not a detected location.
const DEFAULT_PLACE = { name: 'Chennai', latitude: 13.0827, longitude: 80.2707 };

const NAV = [
  { href: '/', key: 'navHome', Icon: Home },
  { href: '/ask', key: 'navAsk', Icon: MessageSquare },
  { href: '/fishing-zones', key: 'navFishing', Icon: Fish },
  { href: '/sea-conditions', key: 'navConditions', Icon: Waves },
  { href: '/alerts', key: 'navAlerts', Icon: TriangleAlert },
  { href: '/sources', key: 'navSources', Icon: Database },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [lang, setLangState] = useState<Lang>('en');
  const [place, setPlaceState] = useState(DEFAULT_PLACE);
  const [vessel, setVesselState] = useState('small_traditional');
  const [dataMode, setDataMode] = useState('live');
  const [mobileOpen, setMobileOpen] = useState(false);

  // Restore per-session preferences.
  useEffect(() => {
    try {
      const l = localStorage.getItem('orca.lang') as Lang | null;
      if (l && ['en', 'ta', 'hi'].includes(l)) setLangState(l);
      const p = localStorage.getItem('orca.place');
      if (p) setPlaceState(JSON.parse(p));
      const v = localStorage.getItem('orca.vessel');
      if (v) setVesselState(v);
    } catch {
      /* private mode or blocked storage: defaults are fine */
    }
  }, []);

  useEffect(() => {
    api
      .health()
      .then((h) => setDataMode(h.data_mode))
      .catch(() => setDataMode('unknown'));
  }, []);

  const setLang = (l: Lang) => {
    setLangState(l);
    try {
      localStorage.setItem('orca.lang', l);
    } catch {}
  };
  const setPlace = (p: typeof DEFAULT_PLACE) => {
    setPlaceState(p);
    try {
      localStorage.setItem('orca.place', JSON.stringify(p));
    } catch {}
  };
  const setVessel = (v: string) => {
    setVesselState(v);
    try {
      localStorage.setItem('orca.vessel', v);
    } catch {}
  };

  const session: Session = { lang, setLang, place, setPlace, vessel, setVessel, dataMode };

  return (
    <SessionCtx.Provider value={session}>
      <div className="flex h-screen overflow-hidden">
        {/* ---------- Sidebar ---------- */}
        <aside
          className={clsx(
            'fixed z-40 inset-y-0 left-0 w-60 bg-navy-900 border-r border-navy-700 flex flex-col',
            'transition-transform lg:translate-x-0 lg:static lg:z-auto',
            mobileOpen ? 'translate-x-0' : '-translate-x-full'
          )}
        >
          <div className="flex items-center gap-2.5 px-4 h-14 border-b border-navy-700">
            <Anchor className="h-5 w-5 text-teal-400" aria-hidden />
            <div className="leading-tight">
              <div className="font-semibold tracking-wide">{t(lang, 'brand')}</div>
              <div className="text-[10px] text-ink-400">{t(lang, 'brandSub')}</div>
            </div>
            <button
              className="ml-auto lg:hidden text-ink-300"
              onClick={() => setMobileOpen(false)}
              aria-label="Close menu"
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          <nav className="flex-1 overflow-y-auto py-3" aria-label="Main">
            {NAV.map(({ href, key, Icon }) => {
              const active = href === '/' ? pathname === '/' : pathname.startsWith(href);
              return (
                <Link
                  key={href}
                  href={href}
                  title={t(lang, key)}
                  onClick={() => setMobileOpen(false)}
                  className={clsx(
                    'flex items-center gap-3 px-4 py-2.5 text-sm border-l-2 transition-colors',
                    active
                      ? 'border-teal-400 bg-navy-800 text-ink-100'
                      : 'border-transparent text-ink-300 hover:bg-navy-850 hover:text-ink-100'
                  )}
                  aria-current={active ? 'page' : undefined}
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden />
                  <span className="truncate">{t(lang, key)}</span>
                </Link>
              );
            })}
          </nav>

          <div className="border-t border-navy-700 p-3 space-y-2">
            <div>
              <label className="label-xs block mb-1" htmlFor="vessel-select">
                {t(lang, 'vessel')}
              </label>
              <select
                id="vessel-select"
                value={vessel}
                onChange={(e) => setVessel(e.target.value)}
                className="input py-1.5 text-xs"
              >
                <option value="small_traditional">{t(lang, 'smallTraditional')}</option>
                <option value="mechanized">{t(lang, 'mechanized')}</option>
              </select>
            </div>
            {dataMode === 'demo' && (
              <div className="rounded-md bg-amber-500/15 border border-amber-500/40 px-2 py-1.5 text-[11px] text-amber-300 font-semibold text-center">
                {t(lang, 'demoData')}
              </div>
            )}
          </div>
        </aside>

        {mobileOpen && (
          <div
            className="fixed inset-0 bg-black/60 z-30 lg:hidden"
            onClick={() => setMobileOpen(false)}
            aria-hidden
          />
        )}

        {/* ---------- Main ---------- */}
        <div className="flex-1 flex flex-col min-w-0">
          <header className="h-14 border-b border-navy-700 bg-navy-900/80 backdrop-blur flex items-center gap-3 px-4 shrink-0">
            <button
              className="lg:hidden text-ink-300"
              onClick={() => setMobileOpen(true)}
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>

            <PlacePicker lang={lang} place={place} onPick={setPlace} />

            <div className="ml-auto flex items-center gap-2">
              <label className="label-xs hidden sm:block" htmlFor="lang-select">
                {t(lang, 'language')}
              </label>
              <select
                id="lang-select"
                value={lang}
                onChange={(e) => setLang(e.target.value as Lang)}
                className="input w-auto py-1.5 text-xs"
                aria-label={t(lang, 'language')}
              >
                {LANGUAGES.map((l) => (
                  <option key={l.code} value={l.code}>
                    {l.native}
                  </option>
                ))}
              </select>
            </div>
          </header>

          <main className="flex-1 overflow-y-auto min-h-0">{children}</main>

          <footer className="border-t border-navy-700 bg-navy-900 px-4 py-2 text-[11px] text-ink-400 shrink-0">
            {t(lang, 'disclaimer')}
          </footer>
        </div>
      </div>
    </SessionCtx.Provider>
  );
}

function PlacePicker({
  lang,
  place,
  onPick,
}: {
  lang: Lang;
  place: { name: string; latitude: number; longitude: number };
  onPick: (p: { name: string; latitude: number; longitude: number }) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const [results, setResults] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open || q.trim().length < 2) {
      setResults([]);
      return;
    }
    let cancelled = false;
    setBusy(true);
    const id = setTimeout(() => {
      api
        .locationSearch(q.trim())
        .then((r) => !cancelled && setResults(r.results ?? []))
        .catch(() => !cancelled && setResults([]))
        .finally(() => !cancelled && setBusy(false));
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(id);
    };
  }, [q, open]);

  return (
    <div className="relative">
      <button
        className="chip hover:bg-navy-700"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="listbox"
      >
        <Anchor className="h-3.5 w-3.5 text-teal-400" aria-hidden />
        <span className="font-medium">{place.name}</span>
        <span className="text-ink-400 hidden sm:inline">
          {place.latitude.toFixed(3)}, {place.longitude.toFixed(3)}
        </span>
      </button>

      {open && (
        <div className="absolute z-50 mt-2 w-80 card p-2 shadow-xl">
          <input
            autoFocus
            className="input"
            placeholder={t(lang, 'selectLocation')}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            aria-label={t(lang, 'selectLocation')}
          />
          <ul className="mt-2 max-h-64 overflow-y-auto" role="listbox">
            {busy && <li className="px-2 py-2 text-xs text-ink-400">{t(lang, 'loading')}</li>}
            {results.map((r, i) => (
              <li key={`${r.name}-${i}`}>
                <button
                  className="w-full text-left px-2 py-2 rounded hover:bg-navy-800 text-sm"
                  onClick={() => {
                    onPick({ name: r.name, latitude: r.latitude, longitude: r.longitude });
                    setOpen(false);
                    setQ('');
                  }}
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <span>{r.name}</span>
                    <span className="text-[10px] text-ink-400 font-mono">
                      {Number(r.latitude).toFixed(3)}, {Number(r.longitude).toFixed(3)}
                    </span>
                  </div>
                  <div className="text-[11px] text-ink-400">
                    {[r.admin_area, r.country].filter(Boolean).join(' · ')}
                    {r.source ? ` · ${r.source}` : ''}
                  </div>
                </button>
              </li>
            ))}
            {!busy && q.trim().length >= 2 && results.length === 0 && (
              <li className="px-2 py-2 text-xs text-ink-400">No matching location found.</li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
