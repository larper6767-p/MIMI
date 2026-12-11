"""Step 12: numeric Playwright measurement of every VRM intent sign.

Loads MIMI2, sends the same ``rest_pose`` and mapped ``set_intents`` commands
as ``VrmRenderer``, and reads normalized bone world positions, the head
forward/up vectors, the lookAt direction, and expression weights at positive
and negative intent values.  The measured table is recorded in
``READMES/VRM_PHASE1_INVENTORY.md``.

Skipped when MIMI2.vrm, Playwright, or its Chromium browser is unavailable.
"""

from __future__ import annotations

import http.server
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.vrm_map import load_vrm_map  # noqa: E402
from avatar.vrm_renderer import build_rest_pose_args  # noqa: E402

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"
_VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists() or not _VRM_MAP.exists(),
        reason="MIMI2.vrm or config/avatar_maps/vrm.json not present",
    ),
]

_METRICS_JS = """() => {
  const vrm = window.vrm;
  vrm.scene.updateMatrixWorld(true);
  const names = ['head','neck','chest','upperChest','spine',
    'leftShoulder','rightShoulder','leftHand','rightHand'];
  const out = {points:{}, expressions:{}};
  for (const name of names) {
    const n = vrm.humanoid.getNormalizedBoneNode(name);
    if (!n) continue;
    const p = n.getWorldPosition(n.position.clone());
    out.points[name] = {x:p.x,y:p.y,z:p.z};
  }
  const head = vrm.humanoid.getNormalizedBoneNode('head');
  const q = head.getWorldQuaternion(head.quaternion.clone());
  const f = new (head.position.constructor)(0,0,1).applyQuaternion(q);
  const u = new (head.position.constructor)(0,1,0).applyQuaternion(q);
  out.headForward = {x:f.x,y:f.y,z:f.z};
  out.headUp = {x:u.x,y:u.y,z:u.z};
  const d = vrm.lookAt.getLookAtWorldDirection(
    new (head.position.constructor)()
  );
  out.lookAt = {x:d.x,y:d.y,z:d.z};
  for (const name of ['blinkLeft','blinkRight','aa','happy','sad']) {
    out.expressions[name] = vrm.expressionManager.getValue(name) || 0;
  }
  out.autoBlink = window.vrmAutoBlinkEnabled;
  return out;
}"""


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_vrm_intent_signs_and_application() -> None:
    vmap = load_vrm_map(_VRM_MAP)
    server, base = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_page(viewport={"width": 800, "height": 1000})
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'"
            )
            page.evaluate(
                """([path,url]) => window.handleCommand(
                    JSON.stringify({type:'load_model',path,url})
                )""",
                [str(_MIMI2), f"{base}/characters/MIMI2.vrm"],
            )
            page.wait_for_function(
                "() => window.vrm && window.vrm.humanoid"
                " && window.vrm.scene && window.vrm.scene.parent",
                timeout=30000,
            )
            loaded = page.evaluate(
                """() => ({
                    bones: Object.keys(window.vrm.humanoid.humanBones),
                    expressions: window.vrm.expressionManager.expressions
                      .map(e => e.expressionName),
                    hasLookAt: !!window.vrm.lookAt,
                })"""
            )
            bones = set(loaded["bones"])
            expressions = set(loaded["expressions"])
            page.evaluate(
                """bones => window.handleCommand(JSON.stringify({
                    type:'play_gesture', name:'rest_pose', args:{bones}
                }))""",
                build_rest_pose_args(vmap),
            )

            def settle() -> None:
                page.evaluate(
                    "() => new Promise(r => requestAnimationFrame("
                    "() => requestAnimationFrame("
                    "() => requestAnimationFrame(r))))"
                )

            def send(intents: dict[str, float]) -> dict:
                pose = vmap.intents_to_pose(
                    intents,
                    {},
                    humanoid_bones=bones,
                    expressions=expressions,
                    has_lookat=loaded["hasLookAt"],
                )
                page.evaluate(
                    "pose => window.handleCommand("
                    "JSON.stringify({type:'set_intents',pose}))",
                    pose.to_dict(),
                )
                settle()
                return page.evaluate(_METRICS_JS)

            def clear() -> dict:
                return send({})

            clear()
            baseline = clear()

            def fwd(metrics: dict, axis: str) -> float:
                return metrics["headForward"][axis]

            def up(metrics: dict, axis: str) -> float:
                return metrics["headUp"][axis]

            table: list[tuple[str, float, float, float, float]] = []

            def check_sign(
                intent: str,
                plus: float,
                minus: float,
                metric,
                threshold: float = 0.05,
            ) -> None:
                mp = send({intent: plus})
                mm = send({intent: minus})
                vp, vm = metric(mp), metric(mm)
                table.append((intent, plus, vp, minus, vm))
                print(
                    f"{intent:16s} {plus:+6.2f} -> {vp:+.6f}   "
                    f"{minus:+6.2f} -> {vm:+.6f}   delta {vp - vm:+.6f}"
                )
                assert vp - vm > threshold, (
                    f"{intent}: + and - must differ in the anatomical direction"
                )
                clear()

            # Anatomical + directions: yaw left, pitch chin-up, roll toward
            # the character's left shoulder.  The metric is the signed component
            # that best exposes that rotation.
            check_sign("head.yaw", 20.0, -20.0, lambda m: fwd(m, "x"), 0.6)
            check_sign("head.pitch", 20.0, -20.0, lambda m: fwd(m, "y"), 0.6)
            check_sign("head.roll", 20.0, -20.0, lambda m: up(m, "x"), 0.6)
            check_sign("body.yaw", 8.0, -8.0, lambda m: fwd(m, "x"), 0.25)
            check_sign("body.pitch", 8.0, -8.0, lambda m: fwd(m, "y"), 0.25)
            check_sign("body.roll", 8.0, -8.0, lambda m: up(m, "x"), 0.25)
            check_sign("chest.yaw", 8.0, -8.0, lambda m: fwd(m, "x"), 0.25)
            check_sign("chest.pitch", 8.0, -8.0, lambda m: fwd(m, "y"), 0.25)
            check_sign(
                "eyes.x", 0.8, -0.8, lambda m: m["lookAt"]["x"], 0.5
            )
            check_sign(
                "eyes.y", 0.8, -0.8, lambda m: m["lookAt"]["y"], 0.5
            )

            # Clavicle yaw turns the shoulder line: the character's left hand
            # goes back while the right hand comes forward.
            for intent in ("shoulders.yaw", "shoulders.pitch"):
                plus = send({intent: 10.0})
                minus = send({intent: -10.0})
                left_z = plus["points"]["leftHand"]["z"]
                right_z = plus["points"]["rightHand"]["z"]
                baseline_left = baseline["points"]["leftHand"]["z"]
                baseline_right = baseline["points"]["rightHand"]["z"]
                print(
                    f"{intent:16s} +10 -> leftHand.z {left_z:+.6f} "
                    f"rightHand.z {right_z:+.6f}"
                )
                if intent == "shoulders.yaw":
                    assert left_z < baseline_left - 0.02
                    assert right_z > baseline_right + 0.02
                    assert (
                        minus["points"]["leftHand"]["z"]
                        > baseline_left + 0.02
                    )
                else:
                    assert left_z < baseline_left - 0.02
                    assert right_z < baseline_right - 0.02
                    assert (
                        minus["points"]["leftHand"]["z"]
                        > baseline_left + 0.02
                    )
                    assert (
                        minus["points"]["rightHand"]["z"]
                        > baseline_right + 0.02
                    )
                clear()

            left_open = send({"eye.left.open": 0.2})
            right_open = send({"eye.right.open": 0.2})
            assert left_open["expressions"]["blinkLeft"] == pytest.approx(0.8)
            assert right_open["expressions"]["blinkRight"] == pytest.approx(0.8)
            assert left_open["autoBlink"] is False
            assert right_open["autoBlink"] is False
            clear()
            assert page.evaluate(
                "() => window.vrmAutoBlinkEnabled"
            ) is True

            mouth = send({"mouth.open": 0.8})
            assert mouth["expressions"]["aa"] == pytest.approx(0.8)
            smile = send({"mouth.smile": 1.0})
            assert smile["expressions"]["happy"] == pytest.approx(1.0)
            assert smile["expressions"]["sad"] == pytest.approx(0.0)
            frown = send({"mouth.smile": -0.6})
            assert frown["expressions"]["happy"] == pytest.approx(0.0)
            assert frown["expressions"]["sad"] == pytest.approx(0.3)
            clear()

            breath0 = send({"breath": 0.0})
            breath1 = send({"breath": 1.0})
            breath_delta = (
                breath1["headForward"]["y"] - breath0["headForward"]["y"]
            )
            print(
                f"breath           0.00 -> {breath0['headForward']['y']:+.6f}   "
                f"1.00 -> {breath1['headForward']['y']:+.6f}   "
                f"delta {breath_delta:+.6f}"
            )
            assert breath_delta > 0.03
            clear()

            # The offsets are re-applied every frame and sit on top of the rest
            # pose: 30 manual updates must not drift, and the arms stay down.
            posed = send({"head.yaw": 20.0})
            first = fwd(posed, "x")
            page.evaluate(
                "() => { for (let i=0;i<30;i++) window.vrm.update(1/60); }"
            )
            after = page.evaluate(_METRICS_JS)
            print(
                f"persistence      headForward.x {first:+.6f} -> "
                f"{fwd(after, 'x'):+.6f}; leftHand.y "
                f"{after['points']['leftHand']['y']:+.6f}"
            )
            assert fwd(after, "x") == pytest.approx(first, abs=1e-6)
            assert after["points"]["leftHand"]["y"] > 0.9

            print("\nMeasured MIMI2 intent signs:")
            for intent, plus, vp, minus, vm in table:
                print(
                    f"  {intent:16s} {plus:+6.2f} {vp:+.6f}   "
                    f"{minus:+6.2f} {vm:+.6f}"
                )
    finally:
        server.shutdown()
        server.server_close()
