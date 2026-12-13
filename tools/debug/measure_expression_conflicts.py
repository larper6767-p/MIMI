"""Step 16i: measure VRM mood/expression conflicts with blink and mouth.

For every expression on the model this reports the morph-target binds (mesh,
morph name, weight), whether their morph names overlap the blink or mouth
viseme morphs, the overrideBlink/overrideMouth/overrideLookAt flags, and the
*geometric* conflict measured by the page: how much the expression closes the
eyes or opens the mouth, in blink / aa units.  VRoid presets are combined
morphs (``Fcl_ALL_Joy``), so name overlap alone misses the conflict.

It then drives each configured mood while "speaking" (aa = 0.4) with blink
open and closed, and reports the resulting eye and mouth state.

Usage:

    .\\.venv\\Scripts\\python.exe tools/debug/measure_expression_conflicts.py
    .\\.venv\\Scripts\\python.exe tools/debug/measure_expression_conflicts.py --model characters/MIMI2.vrm
"""

from __future__ import annotations

import argparse
import http.server
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_moods import (  # noqa: E402
    face_safe_weights,
    load_vrm_moods,
)

MOODS_PATH = ROOT / "config" / "vrm_moods.json"

_BLINK = ("blink", "blinkLeft", "blinkRight")
_MOUTH = ("aa", "ih", "ou", "ee", "oh")


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


_EXPRESSION_JS = """
() => {
  const manager = window.vrm.expressionManager;
  return manager.expressions.map((e) => ({
    name: e.expressionName,
    overrideBlink: e.overrideBlink,
    overrideMouth: e.overrideMouth,
    overrideLookAt: e.overrideLookAt,
    binds: e.binds.map((b) => {
      if (Array.isArray(b.primitives) && typeof b.index === 'number') {
        const morphs = [];
        for (const mesh of b.primitives) {
          for (const [name, idx] of Object.entries(mesh.morphTargetDictionary || {})) {
            if (idx === b.index && !morphs.includes(name)) morphs.push(name);
          }
        }
        return {
          kind: 'morph',
          mesh: b.primitives.map((m) => m.name || '').join(','),
          morphs, index: b.index, weight: b.weight,
        };
      }
      return {
        kind: b.material ? 'material' : 'other',
        type: String(b.type || ''), weight: b.weight ?? null,
      };
    }),
  }));
}
"""

_APPLY_JS = """
(weights) => window.vrmApplyFace(weights)
"""


def _load(page, base: str, model: Path) -> None:
    page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof window.handleCommand === 'function'", timeout=10000
    )
    page.evaluate(
        """([path, url]) => window.handleCommand(JSON.stringify({
          type: 'load_model', path, url,
        }))""",
        [str(model), f"{base}/{model.relative_to(ROOT).as_posix()}"],
    )
    page.wait_for_function(
        "() => window.vrm && window.vrm.scene && window.vrm.scene.parent"
        " && window.vrmLoadedGeneration >= 1",
        timeout=60000,
    )


def _morph_names(expression: dict) -> set[str]:
    names: set[str] = set()
    for bind in expression["binds"]:
        if bind["kind"] == "morph":
            names.update(bind.get("morphs") or ())
    return names


def _measure_model(page, base: str, model: Path, moods) -> dict:
    _load(page, base, model)
    expressions = page.evaluate(_EXPRESSION_JS)
    by_name = {item["name"]: item for item in expressions}
    blink_morphs = set().union(
        *(_morph_names(by_name[name]) for name in _BLINK if name in by_name)
    )
    mouth_morphs = set().union(
        *(_morph_names(by_name[name]) for name in _MOUTH if name in by_name)
    )
    conflicts = page.evaluate("() => window.vrmExpressionConflicts()")
    overrides = page.evaluate("() => window.vrmExpressionOverridePolicy()")

    report_expressions = []
    for item in expressions:
        morphs = _morph_names(item)
        conflict = conflicts.get(item["name"], {})
        report_expressions.append({
            "name": item["name"],
            "overrideBlink": item["overrideBlink"],
            "overrideMouth": item["overrideMouth"],
            "overrideLookAt": item["overrideLookAt"],
            "morphs": sorted(morphs),
            "binds": [
                bind for bind in item["binds"] if bind["kind"] == "morph"
            ],
            "overlaps_blink": sorted(morphs & blink_morphs),
            "overlaps_mouth": sorted(morphs & mouth_morphs),
            "eye_close_per_unit": conflict.get("eye", 0.0),
            "mouth_open_per_unit": conflict.get("mouth", 0.0),
        })

    mood_rows = {}
    for mood_name in moods.mood_names():
        spec = moods.spec(mood_name)
        weights = dict(spec.expressions) if spec else {}
        safe = face_safe_weights(
            spec,
            conflicts,
            speaking=True,
            eye_open_floor=moods.eye_open_floor,
            speaking_mouth_budget=moods.speaking_mouth_budget,
            idle_mouth_budget=moods.idle_mouth_budget,
        )
        row = {"expressions": weights, "face_safe_expressions": safe}
        for blink in (0, 1):
            row[f"blink_{blink}"] = page.evaluate(
                _APPLY_JS, {**weights, "aa": 0.4, "blink": float(blink)}
            )
            row[f"safe_blink_{blink}"] = page.evaluate(
                _APPLY_JS, {**safe, "aa": 0.4, "blink": float(blink)}
            )
        mood_rows[mood_name] = row

    return {
        "model": model.name,
        "blink_morphs": sorted(blink_morphs),
        "mouth_morphs": sorted(mouth_morphs),
        "expression_override_policy": overrides,
        "expressions": report_expressions,
        "moods": mood_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model", action="append", default=None,
        help="VRM path relative to the repo (repeatable)",
    )
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    models = [
        ROOT / path for path in (args.model or ["characters/MIMI2.vrm"])
    ]
    moods = load_vrm_moods(MOODS_PATH)
    server, base = _serve()
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 800, "height": 1000})
            results = [
                _measure_model(page, base, model, moods) for model in models
            ]
            browser.close()
    finally:
        server.shutdown()

    text = json.dumps(results, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
