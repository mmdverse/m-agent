"""The conversational trigger: "fix it" after a failure starts a real repair turn.

No button, no menu. When a turn has failed and the user asks for it to be fixed, the
next message becomes a **repair turn**:

    user message ─► Task(run) ─► repair_jobs(parent_run_id = failed run)
                 └─► background job ─► segments (diagnose → attempts → verify)
                                    └─► assistant message with the honest outcome
                                    └─► resume the interrupted turn when the fix is green

The repair turn is a normal turn in every other respect: it persists its own messages,
its own segments and its own task row, so it survives a reload and can be replayed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any

from app.core import config
from app.core.events import events
from app.database.models import Conversation, Message, SessionLocal, Task, TaskStep, utcnow
from app.nextgen import repair_runner

logger = logging.getLogger("magent.nextgen.repair_turn")

DB = str(config.DB_PATH)

# Deliberately narrow: only an explicit "fix this" after a failure, never a bare word
# that could hijack an ordinary request.
PATTERNS_FA = (
    r"درستش کن", r"درستش کنی", r"حلش کن", r"حل کن", r"رفعش کن", r"رفع کن",
    r"ترمیمش کن", r"ترمیم کن", r"برطرفش کن", r"برطرف کن", r"دیباگش کن", r"دیباگ کن",
    r"تعمیرش کن", r"تعمیر کن", r"این خطا رو حل", r"این ارور رو حل", r"مشکل رو حل",
    r"مشکلو حل", r"ارور رو درست", r"خطا رو درست", r"خودت درستش کن",
)
PATTERNS_EN = (
    r"\bfix it\b", r"\bfix this\b", r"\brepair it\b", r"\brepair this\b",
    r"\bresolve it\b", r"\bsolve it\b", r"\bdebug it\b", r"\bfix the (?:error|issue|bug)",
    r"\bfix that\b", r"\bplease fix\b", r"\bmake it work\b",
)


def looks_like_repair(message: str) -> bool:
    text = (message or "").strip().lower()
    if not text or len(text) > 400:
        return False
    low_fa = (message or "").strip()
    return any(re.search(p, low_fa, re.I) for p in PATTERNS_FA) or \
        any(re.search(p, text, re.I) for p in PATTERNS_EN)


def last_failed_run(conversation_id: str) -> dict[str, Any] | None:
    """The most recent turn in this conversation that did not finish cleanly."""
    from app.core import config as _cfg
    if not conversation_id:
        return None
    with SessionLocal() as db:
        rows = (db.query(Task)
                .filter(Task.conversation_id == conversation_id)
                .order_by(Task.created_at.desc()).limit(12).all())
        for t in rows:
            if (t.request or "").strip() and _is_repair_request(t.request):
                continue                        # do not repair a repair
            steps = db.query(TaskStep).filter(TaskStep.task_id == t.id).all()
            bad_step = next((s for s in steps if s.status in ("failed", "interrupted", "cancelled")
                             or (s.error or "").strip()), None)
            if t.status in ("failed", "interrupted", "cancelled") or bad_step is not None:
                return {"run_id": t.id, "status": t.status,
                        "error": (t.error or "")[:2000],
                        "step_id": bad_step.id if bad_step else "",
                        "step_error": (bad_step.error if bad_step else "")[:2000],
                        "request": (t.request or "")[:300]}
    return None


def _is_repair_request(text: str) -> bool:
    return looks_like_repair(text)


async def maybe_start(req: Any) -> dict[str, Any] | None:
    """Hook for `POST /api/conversations/chat`. Returns a repair turn or None."""
    if not looks_like_repair(getattr(req, "message", "")):
        return None
    target = last_failed_run(getattr(req, "conversation_id", "") or "")
    if not target:
        return None
    return await start(req, target)


async def start(req: Any, target: dict[str, Any]) -> dict[str, Any]:
    """Create the repair turn, persist everything, then run the job in the background."""
    repair_run = "run-" + uuid.uuid4().hex[:16]
    conversation_id = getattr(req, "conversation_id", "") or ""
    parent_run = target["run_id"]

    with SessionLocal() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            conv = Conversation(id=uuid.uuid4().hex[:16],
                                title=(getattr(req, "message", "") or "repair")[:60],
                                auto_model=True)
            db.add(conv)
            db.flush()
            conversation_id = conv.id
        db.add(Message(id=uuid.uuid4().hex[:16], conversation_id=conversation_id, role="user",
                       content=getattr(req, "message", ""), run_id=repair_run,
                       metadata_json={"repair_of": parent_run}))
        db.add(Task(id=repair_run, conversation_id=conversation_id,
                    project_id=getattr(req, "project_id", None) or conv.project_id,
                    request=getattr(req, "message", ""), status="running",
                    plan={"kind": "repair", "parent_run_id": parent_run}))
        db.commit()

    repair_id = repair_runner.create(DB, run_id=repair_run, conversation_id=conversation_id,
                                     parent_run_id=parent_run,
                                     reason=f"user requested a fix after {target['status']}")
    try:
        from app.nextgen import segments
        segments.append(run_id=repair_run, conversation_id=conversation_id, kind="repair",
                        status="info",
                        title=f"repair requested for {parent_run}",
                        body=(target.get("step_error") or target.get("error") or "")[:600],
                        payload={"parent_run_id": parent_run, "repair_id": repair_id})
    except Exception:
        pass
    await events.emit("repair_started", f"Repairing {parent_run}",
                      run_id=repair_run, status="running", component="repair",
                      data={"parent_run_id": parent_run, "repair_id": repair_id})

    asyncio.create_task(_run_and_answer(repair_run, repair_id, conversation_id, parent_run,
                                        target))
    return {"run_id": repair_run, "conversation_id": conversation_id,
            "status": "repairing", "repair_id": repair_id, "parent_run_id": parent_run}


async def _run_and_answer(repair_run: str, repair_id: str, conversation_id: str,
                          parent_run: str, target: dict[str, Any]) -> None:
    from app.core import config as _cfg
    outcome: dict[str, Any] = {"ok": False}
    try:
        outcome = await repair_runner.execute_async(
            DB, repair_id, allow_self=True, patch=True, reproduce=True, auto_restart=True)
    except Exception as e:
        logger.exception("repair_turn_failed repair_id=%s", repair_id)
        outcome = {"ok": False, "error": f"{type(e).__name__}: {e}", "state": "failed"}
    try:
        text = _summary(outcome, target)
        with SessionLocal() as db:
            db.add(Message(id=uuid.uuid4().hex[:16], conversation_id=conversation_id,
                           role="assistant", content=text, run_id=repair_run,
                           metadata_json={"repair_of": parent_run, "repair_id": repair_id,
                                          "repair_state": outcome.get("state")}))
            t = db.get(Task, repair_run)
            if t:
                t.status = "completed" if outcome.get("state") in ("done", "verified") else "failed"
                t.result = text
                t.error = "" if outcome.get("state") in ("done", "verified") else str(
                    outcome.get("error") or "")[:1500]
                t.finished_at = utcnow()
                t.artifacts = []
            db.commit()
        await events.emit("task_done", text[:300], run_id=repair_run,
                          status="completed" if outcome.get("state") in ("done", "verified")
                          else "failed", component="repair",
                          data={"parent_run_id": parent_run, "state": outcome.get("state")})
        if (outcome.get("restart") or {}).get("recorded"):
            await events.emit("repair_restart",
                              "Backend fixed; restarting to load it, then the turn resumes",
                              run_id=repair_run, status="info", component="repair")
    except Exception:
        logger.exception("repair_turn_answer_failed repair_id=%s", repair_id)


def _summary(outcome: dict[str, Any], target: dict[str, Any]) -> str:
    state = str(outcome.get("state") or "failed")
    status = str(outcome.get("status") or "")
    parent = target.get("run_id")
    restart = outcome.get("restart") or {}
    touched = outcome.get("touched") or []

    if state == "verified" or (state == "done" and status in ("REPAIRED", "IMPROVED")):
        lines = ["✅ مشکل پیدا و برطرف شد.", f"- اجرای مشکل‌دار: `{parent}`"]
        if touched:
            lines.append("- فایل‌های اصلاح‌شده: " + ", ".join(f"`{p}`" for p in touched[:6]))
        if restart.get("recorded"):
            lines.append("- سورس بک‌اند عوض شد؛ برای بارگذاری نسخهٔ جدید ری‌استارت می‌شود و "
                         "بعد همان نوبت نیمه‌کاره خودکار ادامه می‌یابد.")
        elif outcome.get("resume"):
            lines.append("- نوبت مشکل‌دار از همان‌جا ادامه یافت.")
        else:
            lines.append("- اصلاح اعمال شد؛ ادامهٔ خودکار ممکن نبود و می‌توانی از «ادامه» استفاده کنی.")
        return "\n".join(lines)

    if state == "needs_model":
        kinds = [str(k) for k in (outcome.get("attempt_kinds") or [])]
        klass = str(outcome.get("klass") or "")
        next_step = str(outcome.get("next_step") or "").strip()
        if "patch" not in kinds:
            # No code patch was ever attempted: this failure is not a code defect, so
            # blaming "the model channel" was misleading. Say what it actually is.
            lines = ["⚠️ این خطا از جنس «باگ در کد» نبود، پس چیزی برای پچ‌کردن پیدا نشد.",
                     f"- اجرا: `{parent}`",
                     f"- نوع خطا: `{klass or status or state}`"]
            if next_step:
                lines.append(f"- کار درست: {next_step}")
            lines.append("- اگر جواب اشتباه است، بگو کدام مرحله و چه انتظاری داشتی تا دقیق‌تر دنبالش بروم.")
            return "\n".join(lines)
        return ("⚠️ علت را دقیق پیدا کردم، ولی برای اصلاحش پچ لازم است و مدل به‌عنوان "
                "پچ‌ساز در دسترس نبود. تشخیص و بازتولید حداقلی ثبت شد.\n\n"
                f"- اجرا: `{parent}`\n- وضعیت: `{status or state}`\n- نوع خطا: `{klass or '-'}`")

    if state == "restart_pending":
        return ("🔧 اصلاح انجام و تأیید شد. برای اثرگذاری باید سرویس دوباره بارگذاری شود؛ "
                "بعد از ری‌استارت، نوبت نیمه‌کاره خودکار ادامه می‌یابد.")

    return ("❌ نتوانستم مطمئن برطرفش کنم و ادعای الکی نمی‌کنم.\n\n"
            f"- اجرا: `{parent}`\n- وضعیت: `{status or state}`\n"
            "- قدم بعدی: علت و بازتولید حداقلی ثبت شد؛ با دستور دقیق‌تری ادامه می‌دهم.")
