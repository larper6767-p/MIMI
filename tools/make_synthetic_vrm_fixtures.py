"""Generate small, self-authored VRM fixtures for model-agnostic tests.

The committed fixtures under ``tests/fixtures`` are original procedural test
data (CC0-1.0).  They contain no third-party meshes, textures, or rig data.
The generator writes minimal binary glTF 2.0 files with a box mesh, a
normalized humanoid hierarchy and enough VRM metadata for three-vrm to load
them:

* ``synthetic_vrm0_sparse.vrm`` - VRM 0.0, 17 humanoid bones (no upperChest,
  shoulders, eyes, jaw, toes or finger bones).
* ``synthetic_vrm1_reduced.vrm`` - VRM 1.0, 50 humanoid bones (includes
  upperChest, shoulders and all 30 finger bones; omits eyes, jaw and toes).

Run from the repository root:
    .venv\\Scripts\\python.exe tools\\make_synthetic_vrm_fixtures.py
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures"
FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")


def _quat_axis(axis: str, degrees: float) -> list[float]:
    import math

    half = math.radians(degrees) / 2.0
    s = math.sin(half)
    return {
        "x": [s, 0.0, 0.0, math.cos(half)],
        "y": [0.0, s, 0.0, math.cos(half)],
        "z": [0.0, 0.0, s, math.cos(half)],
    }[axis]


class _Skeleton:
    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.index: dict[str, int] = {}
        self.parent: dict[str, str | None] = {}
        self.positions: dict[str, list[float]] = {}
        self.rest_rotations: dict[str, list[float]] = {}

    def add(
        self,
        name: str,
        parent: str | None,
        translation: tuple[float, float, float],
        *,
        rest: tuple[str, float] | None = None,
    ) -> None:
        node: dict = {
            "name": name,
            "translation": [float(v) for v in translation],
        }
        if rest is not None:
            node["rotation"] = _quat_axis(*rest)
        self.index[name] = len(self.nodes)
        self.nodes.append(node)
        self.parent[name] = parent
        self.positions[name] = [float(v) for v in translation]

    def finish_hierarchy(self) -> None:
        for name, parent in self.parent.items():
            if parent is not None:
                self.nodes[self.index[parent]].setdefault("children", []).append(
                    self.index[name]
                )


def _build_skeleton(rich: bool) -> tuple[_Skeleton, list[str], list[int]]:
    sk = _Skeleton()
    sk.add("hips", None, (0, 0.95, 0))
    sk.add("spine", "hips", (0, 0.10, 0))
    sk.add("chest", "spine", (0, 0.14, 0))
    chest = "chest"
    if rich:
        sk.add("upperChest", chest, (0, 0.12, 0))
        chest = "upperChest"
    sk.add("neck", chest, (0, 0.16, 0))
    sk.add("head", "neck", (0, 0.12, 0))
    for side, sign in (("left", 1.0), ("right", -1.0)):
        shoulder = chest
        if rich:
            sk.add(f"{side}Shoulder", chest, (0.03 * sign, 0.10, 0))
            shoulder = f"{side}Shoulder"
        sk.add(
            f"{side}UpperArm",
            shoulder,
            ((0.07 if rich else 0.04) * sign, 0 if rich else 0.10, 0),
        )
        sk.add(f"{side}LowerArm", f"{side}UpperArm", (0.25 * sign, 0, 0))
        sk.add(f"{side}Hand", f"{side}LowerArm", (0.24 * sign, 0, 0))
        if rich:
            for finger_index, finger in enumerate(FINGERS):
                if finger == "Thumb":
                    chain = ("Metacarpal", "Proximal", "Distal")
                    base = (0.04 * sign, 0.0, 0.045)
                    lengths = (0.035, 0.03, 0.025)
                else:
                    chain = ("Proximal", "Intermediate", "Distal")
                    base = (
                        0.075 * sign,
                        0.0,
                        (0.04 - finger_index * 0.02),
                    )
                    lengths = (0.035, 0.025, 0.02)
                parent = f"{side}Hand"
                for joint_index, suffix in enumerate(chain):
                    bone = f"{side}{finger}{suffix}"
                    offset = (
                        base if joint_index == 0 else (lengths[joint_index] * sign, 0, 0)
                    )
                    sk.add(bone, parent, offset)
                    parent = bone
        sk.add(f"{side}UpperLeg", "hips", (0.09 * sign, -0.03, 0))
        sk.add(f"{side}LowerLeg", f"{side}UpperLeg", (0, -0.42, 0))
        sk.add(f"{side}Foot", f"{side}LowerLeg", (0, -0.42, 0))
    sk.finish_hierarchy()
    order = [node["name"] for node in sk.nodes]
    return sk, order, list(range(len(order)))


def _box_mesh() -> tuple[bytes, dict, dict]:
    # A simple 0.34 x 1.52 x 0.22 m box centred at y=0.76.
    x, y0, y1, z = 0.17, 0.0, 1.52, 0.11
    verts = [
        (-x, y0, -z), (x, y0, -z), (x, y1, -z), (-x, y1, -z),
        (-x, y0, z), (x, y0, z), (x, y1, z), (-x, y1, z),
    ]
    indices = [
        0, 1, 2, 0, 2, 3,
        4, 6, 5, 4, 7, 6,
        0, 4, 5, 0, 5, 1,
        1, 5, 6, 1, 6, 2,
        2, 6, 7, 2, 7, 3,
        3, 7, 4, 3, 4, 0,
    ]
    pos = struct.pack(f"<{len(verts) * 3}f", *[v for p in verts for v in p])
    pad_pos = (4 - len(pos) % 4) % 4
    pos += b"\x00" * pad_pos
    idx = struct.pack(f"<{len(indices)}H", *indices)
    pad_idx = (4 - len(idx) % 4) % 4
    idx += b"\x00" * pad_idx
    blob = pos + idx
    mins = [-x, y0, -z]
    maxs = [x, y1, z]
    gltf_mesh = {
        "primitives": [
            {
                "attributes": {"POSITION": 0},
                "indices": 1,
                "mode": 4,
            }
        ]
    }
    accessors = [
        {
            "bufferView": 0,
            "componentType": 5126,
            "count": len(verts),
            "type": "VEC3",
            "min": mins,
            "max": maxs,
        },
        {
            "bufferView": 1,
            "componentType": 5123,
            "count": len(indices),
            "type": "SCALAR",
        },
    ]
    views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(pos)},
        {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx)},
    ]
    return blob, {"mesh": gltf_mesh, "accessors": accessors, "views": views}, {}


def _glb(gltf: dict, blob: bytes) -> bytes:
    raw = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    raw += b" " * ((4 - len(raw) % 4) % 4)
    bin_chunk = blob + b"\x00" * ((4 - len(blob) % 4) % 4)
    total = 12 + 8 + len(raw) + (8 + len(bin_chunk) if bin_chunk else 0)
    out = bytearray(struct.pack("<4sII", b"glTF", 2, total))
    out += struct.pack("<II", len(raw), 0x4E4F534A)
    out += raw
    if bin_chunk:
        out += struct.pack("<II", len(bin_chunk), 0x004E4942)
        out += bin_chunk
    return bytes(out)


def make_vrm0_sparse() -> bytes:
    sk, names, _ = _build_skeleton(rich=False)
    mesh_blob, mesh_data, _ = _box_mesh()
    mesh_node_index = len(sk.nodes)
    nodes = list(sk.nodes) + [{"name": "SyntheticBody", "mesh": 0}]
    root_nodes = [sk.index["hips"], mesh_node_index]
    human_bones = [
        {"bone": name, "node": sk.index[name]}
        for name in names
        if name not in {"upperChest", "leftShoulder", "rightShoulder"}
    ]
    max_curve = [0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0]
    degree_map = {"xRange": 90, "yRange": 10, "curve": max_curve}
    gltf = {
        "asset": {
            "version": "2.0",
            "generator": "Step19SyntheticFixture-1.0",
        },
        "extensionsUsed": ["VRM"],
        "extensions": {
            "VRM": {
                "exporterVersion": "Step19SyntheticFixture-1.0",
                "specVersion": "0.0",
                "meta": {
                    "title": "Synthetic Sparse VRM0",
                    "version": "1",
                    "author": "Evelyn test fixtures",
                    "contactInformation": "",
                    "reference": "",
                    "allowedUserName": "Everyone",
                    "violentUses": "Disallow",
                    "sexualUses": "Disallow",
                    "commercialUses": "Allow",
                    "otherPermissionUrl": "",
                    "licenseName": "CC0",
                    "otherLicenseUrl": "",
                },
                "humanoid": {
                    "humanBones": human_bones,
                    "armStretch": 0.05,
                    "legStretch": 0.05,
                    "upperArmTwist": 0.5,
                    "lowerArmTwist": 0.5,
                    "upperLegTwist": 0.5,
                    "lowerLegTwist": 0.5,
                    "feetSpacing": 0.0,
                    "hasTranslationDoF": False,
                },
                "blendShapeMaster": {
                    "blendShapeGroups": [
                        {
                            "name": "happy",
                            "presetName": "joy",
                            "binds": [],
                            "materialValues": [],
                            "isBinary": False,
                        }
                    ]
                },
                "firstPerson": {
                    "firstPersonBone": sk.index["head"],
                    "firstPersonBoneOffset": {"x": 0, "y": 0.06, "z": 0},
                    "meshAnnotations": [],
                    "lookAtTypeName": "Bone",
                    "lookAtHorizontalInner": dict(degree_map),
                    "lookAtHorizontalOuter": dict(degree_map),
                    "lookAtVerticalDown": dict(degree_map),
                    "lookAtVerticalUp": dict(degree_map),
                },
                "secondaryAnimation": {
                    "colliderGroups": [],
                    "boneGroups": [],
                },
                "materialProperties": [],
            }
        },
        "scene": 0,
        "scenes": [{"nodes": root_nodes}],
        "nodes": nodes,
        "meshes": [mesh_data["mesh"]],
        "accessors": mesh_data["accessors"],
        "bufferViews": mesh_data["views"],
        "buffers": [{"byteLength": len(mesh_blob)}],
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.7, 0.8, 1.0]}}],
    }
    return _glb(gltf, mesh_blob)


def make_vrm1_reduced() -> bytes:
    sk, names, _ = _build_skeleton(rich=True)
    mesh_blob, mesh_data, _ = _box_mesh()
    mesh_node_index = len(sk.nodes)
    nodes = list(sk.nodes) + [{"name": "SyntheticBody", "mesh": 0}]
    root_nodes = [sk.index["hips"], mesh_node_index]
    human_bones = {
        name: {"node": sk.index[name]}
        for name in names
    }
    expression = {
        "overrideBlink": "none",
        "overrideLookAt": "none",
        "overrideMouth": "none",
        "morphTargetBinds": [],
        "materialColorBinds": [],
        "textureTransformBinds": [],
        "isBinary": False,
    }
    gltf = {
        "asset": {
            "version": "2.0",
            "generator": "Step19SyntheticFixture-1.0",
        },
        "extensionsUsed": ["VRMC_vrm"],
        "extensions": {
            "VRMC_vrm": {
                "specVersion": "1.0",
                "meta": {
                    "name": "Synthetic Reduced VRM1",
                    "version": "1",
                    "authors": ["Evelyn test fixtures"],
                    "copyrightInformation": "CC0-1.0 self-authored test fixture",
                    "contactInformation": "",
                    "references": [],
                    "thirdPartyLicenses": "",
                    "licenseUrl": "https://vrm.dev/licenses/1.0/",
                    "avatarPermission": "everyone",
                    "allowExcessivelyViolentUsage": False,
                    "allowExcessivelySexualUsage": False,
                    "commercialUsage": "personalNonProfit",
                    "allowPoliticalOrReligiousUsage": False,
                    "allowAntisocialOrHateUsage": False,
                    "creditNotation": "unnecessary",
                    "allowRedistribution": True,
                    "modification": "allowModificationRedistribution",
                },
                "humanoid": {"humanBones": human_bones},
                "firstPerson": {"meshAnnotations": []},
                "expressions": {
                    "preset": {
                        "happy": dict(expression),
                        "aa": dict(expression),
                    }
                },
            }
        },
        "scene": 0,
        "scenes": [{"nodes": root_nodes}],
        "nodes": nodes,
        "meshes": [mesh_data["mesh"]],
        "accessors": mesh_data["accessors"],
        "bufferViews": mesh_data["views"],
        "buffers": [{"byteLength": len(mesh_blob)}],
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.6, 0.7, 1.0]}}],
    }
    return _glb(gltf, mesh_blob)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fixtures = {
        "synthetic_vrm0_sparse.vrm": make_vrm0_sparse(),
        "synthetic_vrm1_reduced.vrm": make_vrm1_reduced(),
    }
    for name, payload in fixtures.items():
        path = OUT / name
        path.write_bytes(payload)
        print(f"wrote {path.relative_to(ROOT)} ({len(payload)} bytes)")


if __name__ == "__main__":
    main()
