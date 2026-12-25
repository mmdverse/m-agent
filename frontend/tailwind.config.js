/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#121110', graphite: '#1D1B19', slate: '#322E2A',
        ivory: '#F4EFE7', 'sec-gray': '#B8AEA1',
        porcelain: '#FAF7F2', 'porcelain-2': '#F1EBE2', stone: '#E0D7C9',
        ink: '#2B2622', 'ink-sec': '#7A7066',
        copper: '#C97B4B', 'copper-soft': '#F3DFCF',
        sage: '#4E9A7B', 'sage-soft': '#DCECE4',
        rose: '#C8655C',
      },
      fontFamily: {
        sans: ['Inter', 'Vazirmatn', 'Noto Sans Arabic', 'system-ui', 'Tahoma', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      boxShadow: {
        luxury: '0 24px 70px -30px rgba(43,32,22,.28), 0 4px 16px -8px rgba(43,32,22,.12)',
        warm: '0 10px 34px -14px rgba(201,123,75,.36)',
        lift: '0 8px 24px -12px rgba(43,32,22,.22)',
      },
      borderRadius: { '2xl': '1.1rem', '3xl': '1.6rem' },
    },
  },
  plugins: [],
}
