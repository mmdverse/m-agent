import type { Lang, NavKey } from '../types'

export const navKeys: NavKey[] = ['chat','operations','infrastructure','studio','diagnostics','projects','agents','providers','browser','mcp','skills','files','memory','settings','logs']

const dict: Record<Lang, Record<string, string>> = {
  fa: {
    chat: 'گفتگو', operations: 'پایش عملیات', infrastructure: 'زیرساخت', studio: 'چندرسانه‌ای', diagnostics: 'تشخیص و قابلیت‌ها', projects: 'پروژه‌ها', agents: 'عامل‌ها', providers: 'ارائه‌دهندگان',
    browser: 'مرورگر', mcp: 'MCP', skills: 'مهارت‌ها', files: 'فایل‌ها', memory: 'حافظه', settings: 'تنظیمات', backendLogs: 'لاگ‌های بک‌اند',
    newChat: 'گفتگوی جدید', send: 'ارسال', stop: 'توقف', resume: 'ادامه', autoModel: 'خودکار',
    addProvider: 'افزودن ارائه‌دهنده', name: 'نام', baseUrl: 'آدرس Base URL', apiKey: 'کلید API',
    modelId: 'شناسه مدل', displayName: 'نام نمایشی', advanced: 'تنظیمات پیشرفته',
    testConnection: 'تست اتصال', fetchModels: 'دریافت مدل‌ها', addModel: 'افزودن مدل',
    setDefault: 'پیش‌فرض', enable: 'فعال', disable: 'غیرفعال', delete: 'حذف', edit: 'ویرایش',
    dark: 'تاریک', light: 'روشن', system: 'سیستم', language: 'زبان', theme: 'پوسته',
    timeline: 'زمان‌خط اجرا', activity: 'فعالیت عامل', reasoning: 'روند اندیشیدن', runDetails: 'جزئیات اجرا', copied: 'کپی شد', more: 'بیشتر', noActivity: 'هنوز فعالیتی ثبت نشده است', elapsed: 'زمان سپری‌شده', idle: 'آماده', thinking: 'در حال اندیشیدن',
    searching: 'در حال جستجو', executing: 'در حال اجرا', completed: 'تکمیل شد', error: 'خطا',
    listening: 'گوش می‌دهد', speaking: 'در حال پاسخ',
    noProviders: 'هنوز ارائه‌دهنده‌ای اضافه نشده است. برای شروع، تنها چهار فیلد را پر کنید.',
    placeholder: 'درخواستی بدهید…',
    save: 'ذخیره', cancel: 'انصراف', close: 'بستن', refresh: 'به‌روزرسانی', upload: 'بارگذاری',
    health: 'سلامت سیستم', autonomy: 'خودمختاری کامل', verified: 'تأیید شده', pending: 'در انتظار',
    searchPlaceholder: 'جستجو…', create: 'ایجاد', install: 'نصب', validate: 'اعتبارسنجی', run: 'اجرا',
    connect: 'اتصال', disconnect: 'قطع اتصال', tools: 'ابزارها', logs: 'گزارش‌ها',
    running: 'در حال اجرا', failed: 'ناموفق', cancelled: 'متوقف شد'
  },
  en: {
    chat: 'Chat', operations: 'Operations', infrastructure: 'Infrastructure', studio: 'Studio', diagnostics: 'Diagnostics', projects: 'Projects', agents: 'Agents', providers: 'Providers',
    browser: 'Browser', mcp: 'MCP', skills: 'Skills', files: 'Files', memory: 'Memory', settings: 'Settings', backendLogs: 'Backend Logs',
    newChat: 'New chat', send: 'Send', stop: 'Stop', resume: 'Resume', autoModel: 'Auto',
    addProvider: 'Add Provider', name: 'Name', baseUrl: 'API Base URL', apiKey: 'API Key',
    modelId: 'Model ID', displayName: 'Display Name', advanced: 'Advanced settings',
    testConnection: 'Test Connection', fetchModels: 'Fetch Models', addModel: 'Add Model',
    setDefault: 'Set Default', enable: 'Enable', disable: 'Disable', delete: 'Delete', edit: 'Edit',
    dark: 'Dark', light: 'Light', system: 'System', language: 'Language', theme: 'Theme',
    timeline: 'Execution Timeline', activity: 'Agent Activity', reasoning: 'Reasoning', runDetails: 'Run details', copied: 'Copied', more: 'More', noActivity: 'No activity yet', elapsed: 'Elapsed', idle: 'Idle', thinking: 'Thinking',
    searching: 'Searching', executing: 'Executing', completed: 'Completed', error: 'Error',
    listening: 'Listening', speaking: 'Speaking',
    noProviders: 'No providers yet. Get started with just four required fields.',
    placeholder: 'Ask m-agent…',
    save: 'Save', cancel: 'Cancel', close: 'Close', refresh: 'Refresh', upload: 'Upload',
    health: 'System Health', autonomy: 'Full Autonomy', verified: 'Verified', pending: 'Pending',
    searchPlaceholder: 'Search…', create: 'Create', install: 'Install', validate: 'Validate', run: 'Run',
    connect: 'Connect', disconnect: 'Disconnect', tools: 'Tools', logs: 'Logs',
    running: 'Running', failed: 'Failed', cancelled: 'Cancelled'
  },
}
export function t(lang: Lang, key: string): string { return dict[lang]?.[key] ?? dict.en[key] ?? key }
