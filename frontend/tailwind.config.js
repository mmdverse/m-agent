/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#0A131E', graphite: '#122032', slate: '#25415D',
        ivory: '#EAF4FC', 'sec-gray': '#92B2CC',
        porcelain: '#F2F8FD', 'porcelain-2': '#E4F0FA', stone: '#CBE1F3',
        ink: '#14293C', 'ink-sec': '#5F7E98',
        copper: '#38A1E8', 'copper-soft': '#D9F0FF',
        sage: '#39A98A', 'sage-soft': '#D8F3EC',
        rose: '#D96B7B',
      },
      fontFamily: {
        sans: ['Inter', 'Vazirmatn', 'Noto Sans Arabic', 'system-ui', 'Tahoma', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      boxShadow: {
        luxury: '0 24px 70px -30px rgba(20,50,84,.26), 0 4px 16px -8px rgba(20,50,84,.12)',
        warm: '0 10px 34px -14px rgba(56,161,232,.42)',
        lift: '0 8px 24px -12px rgba(20,50,84,.20)',
      },
      borderRadius: { '2xl': '1.1rem', '3xl': '1.6rem' },
    },
  },
  plugins: [],
}
