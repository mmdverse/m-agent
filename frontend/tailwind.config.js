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
        porcelain: '#E7E9ED', 'porcelain-2': '#DDE0E6', stone: '#C6CBD4',
        ink: '#1B1E24', 'ink-sec': '#626B78',
        copper: '#4B525E', 'copper-soft': '#DCE0E7',
        sage: '#2E8A6A', 'sage-soft': '#D6EDE4',
        rose: '#B44E5E',
      },
      fontFamily: {
        sans: ['Black Manta Brush', 'Inter', 'Vazirmatn', 'Noto Sans Arabic', 'system-ui', 'Tahoma', 'sans-serif'],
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
