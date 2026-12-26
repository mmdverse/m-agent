/** @type {import('tailwindcss').Config} */
import containerQueries from '@tailwindcss/container-queries'

export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#08090B', graphite: '#101216', slate: '#252A32',
        ivory: '#EAECF0', 'sec-gray': '#8A93A1',
        porcelain: '#0C0E12', 'porcelain-2': '#13161B', stone: '#2A2F38',
        ink: '#EAECF0', 'ink-sec': '#8A93A1',
        copper: '#B0BAC8', 'copper-soft': '#20242C',
        sage: '#5DBB96', 'sage-soft': '#163128',
        rose: '#D47885',
      },
      fontFamily: {
        sans: ['Inter', 'Vazirmatn', 'Noto Sans Arabic', 'system-ui', 'Tahoma', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      boxShadow: {
        luxury: '0 24px 70px -30px rgba(0,0,0,.85), 0 4px 16px -8px rgba(0,0,0,.5)',
        warm: '0 10px 34px -14px rgba(0,0,0,.65)',
        lift: '0 8px 24px -12px rgba(0,0,0,.55)',
      },
      borderRadius: { '2xl': '1.1rem', '3xl': '1.6rem' },
    },
  },
  plugins: [containerQueries],
}
