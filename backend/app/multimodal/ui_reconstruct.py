"""Screenshot-to-Code with Vision spec extraction, real code generation and visual feedback loop."""
from __future__ import annotations
import json, re, time, uuid
from pathlib import Path
from typing import Callable, Any
try:
    from PIL import Image, ImageChops, ImageStat
except ImportError:
    Image = ImageChops = ImageStat = None
from app.core.events import events
from app.files.manager import files
from app.multimodal.engine import multimodal
from app.browser.adapter import browser

SPEC_PROMPT = (
    "Analyze this UI screenshot and return ONLY valid JSON with keys: "
    '{"title": str, "layout": str, "background": "#hex", "text_color": "#hex", "accent": "#hex", '
    '"font_family": str, "spacing": str, "components": [{"type": str, "text": str, "role": str, "approx_width_pct": number}], '
    '"hierarchy": [str], "notes": [str]}. '
    "Extract real visible text, colors, typography, spacing and component relationships. "
    "Do not invent elements that are not visible."
)


class UIReconstruction:
    @staticmethod
    def compare_images(reference: str, screenshot: str) -> dict:
        """Real pixel-level comparison using Pillow (no fabricated pixel-perfect claims)."""
        if Image is None:
            return {"error": "Pillow unavailable on this device; pixel comparison skipped", "mean_abs_diff": 0, "similarity": 0, "pixel_perfect": False}
        a = Image.open(files.resolve(reference, must_exist=True)).convert("RGB")
        b = Image.open(files.resolve(screenshot, must_exist=True)).convert("RGB")
        size = (max(a.width, b.width), max(a.height, b.height))
        a2, b2 = a.resize(size), b.resize(size)
        diff = ImageChops.difference(a2, b2)
        stat = ImageStat.Stat(diff)
        mean_diff = sum(stat.mean) / 3.0
        gray = diff.convert("L")
        hist = gray.histogram()
        total = size[0] * size[1]
        changed = sum(hist[16:])
        return {"reference": reference, "screenshot": screenshot,
                "size": list(size), "mean_abs_diff": round(mean_diff, 2),
                "changed_pixel_ratio": round(changed / max(1, total), 4),
                "similarity": round(1 - changed / max(1, total), 4),
                "pixel_perfect": changed == 0,
                "note": "Comparison performed on real images"}

    @staticmethod
    def parse_spec(text: str) -> dict:
        clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
        m = re.search(r"\{.*\}", clean, re.S)
        if not m: raise ValueError("Vision model did not return a structured UI specification")
        spec = json.loads(m.group(0))
        if not isinstance(spec, dict): raise ValueError("Invalid UI spec")
        return spec

    @staticmethod
    def generate_code(spec: dict, project_name: str) -> dict:
        safe = re.sub(r"[^a-z0-9_-]+", "-", project_name.lower()).strip("-") or "ui-rebuild"
        root = files.resolve(f"projects/{safe}")
        root.mkdir(parents=True, exist_ok=True)
        bg = spec.get("background") or "#090A0B"
        fg = spec.get("text_color") or "#E8E7E1"
        accent = spec.get("accent") or fg
        font = spec.get("font_family") or "system-ui, sans-serif"
        spacing = spec.get("spacing") or "24px"
        components = spec.get("components") or []
        def esc(s): return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        html_parts = [f'<!doctype html><html lang="en"><head><meta charset="utf-8">',
                      f'<meta name="viewport" content="width=device-width,initial-scale=1">',
                      f'<title>{esc(spec.get("title") or safe)}</title><link rel="stylesheet" href="styles.css"></head>',
                      f'<body><main class="page layout-{esc(spec.get("layout") or "column")}">']
        for c in components[:40]:
            if not isinstance(c, dict): continue
            kind = str(c.get("type") or "section").lower()
            text = esc(c.get("text") or "")
            tag = "h1" if kind in ("heading", "title", "hero") else "button" if kind == "button" else (
                  "img" if kind == "image" else "section")
            if tag == "img": html_parts.append('<div class="component image-placeholder" aria-label="image"></div>')
            else: html_parts.append(f'<{tag} class="component {esc(kind)}" data-role="{esc(c.get("role") or "")}">{text}</{tag}>')
        if not components:
            html_parts.append(f'<h1>{esc(spec.get("title") or "Reconstructed UI")}</h1>')
        html_parts.append('</main></body></html>')
        html = "\n".join(html_parts)
        css = (f":root {{ --bg:{bg}; --fg:{fg}; --accent:{accent}; --font:{font}; --gap:{spacing}; }}\n"
               "* { box-sizing:border-box; margin:0; padding:0; }\n"
               "body { background:var(--bg); color:var(--fg); font-family:var(--font); min-height:100dvh; }\n"
               ".page { max-width:1200px; margin:auto; padding:var(--gap); display:flex; flex-direction:column; gap:var(--gap); }\n"
               ".layout-row { flex-direction:row; flex-wrap:wrap; align-items:center; }\n"
               ".layout-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); }\n"
               ".component { padding:12px; border:1px solid color-mix(in srgb,var(--fg) 22%,transparent); border-radius:12px; }\n"
               "h1,h2 { font-weight:500; letter-spacing:-.02em; }\n"
               "button { background:var(--accent); border:none; cursor:pointer; border-radius:10px; padding:10px 18px; }\n"
               ".image-placeholder { min-height:160px; background:color-mix(in srgb,var(--fg) 8%,transparent); }\n"
               "@media (max-width:640px) { .page { padding:16px; } .layout-row { flex-direction:column; } }\n")
        (root / "index.html").write_text(html, encoding="utf-8")
        (root / "styles.css").write_text(css, encoding="utf-8")
        (root / "ui-spec.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding="utf-8")
        files._index(root / "index.html"); files._index(root / "styles.css")
        return {"project": f"projects/{safe}", "files": [f"projects/{safe}/index.html",
                                                          f"projects/{safe}/styles.css",
                                                          f"projects/{safe}/ui-spec.json"],
                "component_count": len(components), "spec": spec}

    @staticmethod
    async def run_loop(reference: str, *, project_name: str = "ui-rebuild", model_id: str | None = None,
                       max_iterations: int = 2, time_budget: int = 180,
                       run_id: str | None = None) -> dict:
        t0 = time.perf_counter()
        await events.emit("ui_reconstruct_start", f"Analyzing reference image {reference}",
                          run_id=run_id, agent="ui_reconstruction", tool="ui_reconstruct",
                          status="running", component="ui_reconstruct")
        vision = await multimodal.analyze_image(reference, prompt=SPEC_PROMPT, model_id=model_id, run_id=run_id)
        spec = UIReconstruction.parse_spec(vision["analysis"])
        generated = UIReconstruction.generate_code(spec, project_name)
        iterations = [{"iteration": 0, "spec": spec, "files": generated["files"]}]
        visual_result: dict = {"verified": False, "reason": ""}
        caps = browser.capabilities()
        if caps["playwright_available"]:
            # Real browser screenshot of the generated local page, bounded by budget
            for i in range(1, max(1, min(5, max_iterations)) + 1):
                if time.perf_counter() - t0 > time_budget: break
                shot_path = f"outputs/rebuild-{uuid.uuid4().hex[:6]}.png"
                try:
                    await browser._pw_screenshot_file(f"{generated['project']}/index.html", shot_path)
                    cmp = UIReconstruction.compare_images(reference, shot_path)
                    iterations.append({"iteration": i, "screenshot": shot_path, "comparison": cmp})
                    if cmp["mean_abs_diff"] < 12 and cmp["changed_pixel_ratio"] < 0.15:
                        visual_result = {"verified": True, "comparison": cmp, "screenshot": shot_path}
                        break
                    feedback = (f"Visual diff: mean_abs_diff={cmp['mean_abs_diff']}, "
                                f"changed_pixel_ratio={cmp['changed_pixel_ratio']}. "
                                "Update the UI spec JSON to reduce these differences. Return ONLY JSON.")
                    rev = await multimodal.analyze_image(reference, prompt=f"{SPEC_PROMPT}\n\n{feedback}\nCurrent spec: {json.dumps(spec)[:2000]}",
                                                         model_id=model_id, run_id=run_id)
                    spec = UIReconstruction.parse_spec(rev["analysis"])
                    generated = UIReconstruction.generate_code(spec, project_name)
                    iterations.append({"iteration": i, "revised_spec": spec})
                except Exception as e:
                    visual_result = {"verified": False, "reason": str(e)[:250]}
                    break
            if not visual_result["verified"] and not visual_result["reason"]:
                comps = [it["comparison"] for it in iterations if it.get("comparison")]
                visual_result = {"verified": False,
                                 "comparison": comps[-1] if comps else None,
                                 "reason": "Real Playwright screenshot compared; iteration budget reached without meeting visual threshold (no pixel-perfect claim)"}
        else:
            visual_result = {"verified": False,
                             "reason": "Playwright/Chromium unavailable in this environment: cannot capture real screenshot for visual comparison. Spec and code were generated with real Vision analysis; no pixel-perfect claim is made."}
        result = {"reference": reference, "vision_model": vision["model"],
                  "generated": generated, "iterations": iterations,
                  "visual_verification": visual_result,
                  "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}
        await events.emit("ui_reconstruct_done", f"UI reconstruction finished (visual verified={visual_result['verified']})",
                          run_id=run_id, agent="ui_reconstruction", tool="ui_reconstruct",
                          status="completed" if visual_result["verified"] else "warning",
                          component="ui_reconstruct", data={"project": generated["project"]})
        return result


ui_reconstruct = UIReconstruction()
