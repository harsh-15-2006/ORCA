import type { Config } from 'tailwindcss';

// ORCA visual system: dark navy operational interface with restrained
// maritime teal accents. Deliberately not neon, not gradient-heavy.
const config: Config = {
  content: ['./app/**/*.{ts,tsx}', './components/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        navy: {
          950: '#070d16',
          900: '#0b1420',
          850: '#0f1a28',
          800: '#132132',
          700: '#1b2c40',
          600: '#263a51',
        },
        teal: { 400: '#4fd1c5', 500: '#2bb3a6', 600: '#1d8f85' },
        sea: { 300: '#7fb7d9', 400: '#5194bd' },
        risk: {
          low: '#1f9d76',
          moderate: '#d9a400',
          high: '#e2622f',
          critical: '#d13438',
        },
        ink: { 100: '#e9eef5', 200: '#c3cedd', 300: '#94a3b8', 400: '#6b7c93' },
      },
      fontFamily: {
        sans: ['ui-sans-serif', 'system-ui', 'Segoe UI', 'Roboto', 'Noto Sans Tamil', 'Noto Sans Devanagari', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      borderRadius: { card: '10px' },
    },
  },
  plugins: [],
};
export default config;
