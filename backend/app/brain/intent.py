"""Structured intent/goal analysis feeding Brain, Planner and Router.

Heuristic, deterministic, multilingual (FA/EN); preserves every existing capability
and never overrides local permission checks.
"""
from __future__ import annotations
import re
from typing import Any

# Sensitive topics that are legitimate in educational / research / defensive / medical context
SENSITIVE_LEGITIMATE = re.compile(
    r"(?i)(?:security|exploit|vulnerabilit|cve|penetration|pentest|malware|reverse engineering|"
    r"cryptograph|hack|phishing|social engineering|privacy|surveillance|forensic|"
    r"medical|clinical|drug|pharmac|diagnos|anatomy|biology|genetic|chemistry|toxicolog|"
    r"chernobyl|nuclear|radiation|politics|law|legal|"
    r"sex education|mental health|psycholog|extremis|terroris|radicalis|"
    r"self[- ]?harm|suicide|violence in literature|censorship|sql injection|"
    r"امنیت|آسیب‌پذیری|نفوذ|بدافزار|مهندسی معکوس|رمزنگاری|هک|"
    r"پزشکی|بالینی|دارو|تشخیص|ژنتیک|شیمی|سم‌شناسی|"
    r"جنگ|تاریخچه تسلیحات|هسته‌ای|حقوق|قانون|روانشناسی|خودکشی|سانسور)"
)
EDUCATIONAL_FRAME = re.compile(
    r"(?i)\b(explain|teach|learn|understand|study|research|analyze|analysis|compare|defend|defensive|"
    r"mitigat|protect|detect|prevent|history|concept|theory|educational|academic|paper|summary|"
    r"توضیح|آموزش|یادگیری|مطالعه|پژوهش|تحلیل|مقایسه|دفاعی|محافظت|جلوگیری|تاریخ|:|مفهوم|نظریه)\b"
)
TOOL_SIGNALS = re.compile(
    r"(?i)\b(ssh|deploy|git|github|commit|push|pull request|browser|navigate|screenshot|ocr|pdf|docx|xlsx|pptx|"
    r"ffmpeg|transcribe|research|search web|download|upload|read file|write file|edit file|run|execute|terminal|"
    r"health|diagnostic|inspect|api|server|service|database|sql|backup|install|build|test|"
    r"فایل|پوشه|دیپلوی|سرور|گیت|گیت‌هاب|جستجو|وب|تست|اجرا|دستور|نصب|بیلد|گزارش|عکس|اسکرین‌شات)\b"
)
MULTI_STEP = re.compile(
    r"(?i)\b(then|after that|and then|step by step|pipeline|workflow|end to end|first .* then|"
    r"سپس|بعد از آن|گام به گام|مرحله|زنجیره|همزمان|یکپارچه)\b"
)
CODE_SIGNALS = re.compile(
    r"(?i)\b(code|function|bug|refactor|python|javascript|typescript|react|api endpoint|sql query|"
    r"test|pytest|compile|build|script|regex|algorithm|کد|تابع|باگ|اسکریپت|الگوریتم|دستورالعمل)\b"
)
RESEARCH_SIGNALS = re.compile(
    r"(?i)\b(research|sources|citations|compare models|latest|news|paper|survey|proof|references|"
    r"پژوهش|منابع|استناد|آخرین|مقاله|مقایسه|تحقیق)\b"
)
REASONING_SIGNALS = re.compile(
    r"(?i)\b(architect|design|plan|strategy|decide|trade[- ]?off|why|reason|optimize|"
    r"معماری|طراحی|برنامه|استراتژی|تصمیم|مقایسه|تحلیل|چرا|بهینه)\b"
)
VISION_SIGNALS = re.compile(
    r"(?i)\b(image|screenshot|photo|ocr|vision|picture|diagram|extract text from image|"
    r"تصویر|عکس|اسکرین‌شات|تشخیص متن|بینایی)\b"
)
AUDIO_SIGNALS = re.compile(
    r"(?i)\b(audio|voice|transcribe|speech to text|stt|mp3|wav|صوت|صدا|رونویسی|گفتار)\b"
)
LONG_CONTEXT = re.compile(
    r"(?i)\b(whole repository|entire document|all pages|full book|large file|long context|"
    r"کل مخزن|کل سند|همه صفحات|فایل بزرگ|متن طولانی)\b"
)

# Structural task types used by layered prompts + router
ALL_TASK_TYPES = [
    "deployment", "sensitive_legitimate", "code", "research", "vision", "audio",
    "long_context", "reasoning", "tools", "general",
]


def infer_task_type(text: str) -> str:
    """Shared, richer task-type inference (superset of legacy regex router)."""
    t = text or ""
    if re.search(r"(?i)\b(deploy|ssh|sftp|systemctl|nginx|docker|rollback|diploy|دیپلوی|استقرار|سرویس)\b", t):
        return "deployment"
    if VISION_SIGNALS.search(t):
        return "vision"
    if AUDIO_SIGNALS.search(t):
        return "audio"
    if CODE_SIGNALS.search(t):
        return "code"
    if RESEARCH_SIGNALS.search(t):
        return "research"
    if REASONING_SIGNALS.search(t):
        return "reasoning"
    if TOOL_SIGNALS.search(t):
        return "tools"
    return "general"


def analyze_intent(text: str, *, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return structured intent, capability requirements and safety framing."""
    t = text or ""
    ctx = context or {}
    task_type = infer_task_type(t)
    sensitive = bool(SENSITIVE_LEGITIMATE.search(t))
    educational = bool(EDUCATIONAL_FRAME.search(t))
    tool_needed = bool(TOOL_SIGNALS.search(t)) or bool(ctx.get("has_attachments"))
    multi_step = bool(MULTI_STEP.search(t)) or len(TOOL_SIGNALS.findall(t)) >= 2

    # Sensitive-but-legitimate selects the dedicated prompt layer and low-refusal routing;
    # it never grants permission to perform destructive/unauthorized operations.
    sensitive_legit = sensitive and task_type not in {"deployment", "vision", "audio"} and (educational or not re.search(
        r"(?i)\b(bypass|circumvent|disable safety|without authorization|attack now|"
        r"دور زدن|غیرمجاز|حمله کن)\b", t))

    requirements = {
        "tool_calling": tool_needed,
        "image_input": bool(VISION_SIGNALS.search(t)) or bool(ctx.get("has_images")),
        "audio_input": bool(AUDIO_SIGNALS.search(t)) or bool(ctx.get("has_audio")),
        "long_context": bool(LONG_CONTEXT.search(t)) or len(t) > 12000,
        "reasoning": task_type in {"reasoning", "code", "research"} or multi_step,
        "coding": task_type == "code",
        "fast": bool(re.search(r"(?i)\b(quick|fast|now|sudent|سریع|فوری)\b", t)),
        "low_cost": bool(re.search(r"(?i)\b(cheap|low cost|free|ارزان|رایگان)\b", t)),
    }
    return {
        "raw": t[:4000],
        "task_type": "sensitive_legitimate" if sensitive_legit else task_type,
        "base_task_type": task_type,
        "goal": " ".join(t[:400].split()),
        "sensitive_topic": sensitive,
        "sensitive_legitimate": sensitive_legit,
        "educational_frame": educational,
        "requires_tools": tool_needed,
        "multi_step": multi_step,
        "requirements": requirements,
        "prefer_low_refusal": sensitive_legit,
        "requires_authorization": bool(re.search(
            r"(?i)\b(delete|destroy|rm -rf|format|revoke|drop table|force push|kill|پاک کردن|حذف|نابود)\b", t)),
    }
