#!/usr/bin/env python3
"""Free 3D Asset Factory — Prototype 01: procedural test character.

Builds a T-pose humanoid out of bmesh primitives, creates a 17-bone armature,
skins the mesh with distance-based weights, authors a looping "IdleWave" action
and exports one self-contained GLB. No UI, no GPU, no render: background mode
only, so it runs on a stock GitHub-hosted CPU runner.

Usage:
    blender -b --factory-startup --python blender/create_character.py -- \
        --out assets/character.glb --meta assets/character.meta.json

Written against Blender 4.5 LTS (api 4.5). See README.md for the pinned build.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

# --------------------------------------------------------------------------
# Character proportions (metres, Z-up, character faces -Y)
# --------------------------------------------------------------------------

Z_ANKLE = 0.10
Z_KNEE = 0.48
Z_HIP = 0.92
Z_WAIST = 0.98
Z_CHEST = 1.30
Z_SHOULDER = 1.40
Z_NECK = 1.44
Z_HEAD = 1.66

LEG_X = 0.10
ARM_X = 0.19          # where the arm leaves the chest
ELBOW_X = 0.45
WRIST_X = 0.68
HAND_X = 0.74

HEAD_RADIUS = 0.135

FPS = 24
FRAME_START = 1
FRAME_END = 49        # 48 frames == exactly 2.0 s, and pose(49) == pose(1)

# --------------------------------------------------------------------------
# Materials
# --------------------------------------------------------------------------

MATERIALS = [
    # name, base colour (linear-ish sRGB values), roughness, metallic
    ("Skin", (0.86, 0.67, 0.55, 1.0), 0.62, 0.0),
    ("Shirt", (0.18, 0.42, 0.75, 1.0), 0.55, 0.0),
    ("Pants", (0.16, 0.18, 0.24, 1.0), 0.70, 0.0),
    ("Boots", (0.09, 0.09, 0.11, 1.0), 0.45, 0.0),
    ("Eyes", (0.04, 0.04, 0.05, 1.0), 0.25, 0.0),
]
MATERIAL_INDEX = {name: i for i, (name, *_rest) in enumerate(MATERIALS)}

# --------------------------------------------------------------------------
# Armature: name, head, tail, parent, connected
# --------------------------------------------------------------------------

BONES = [
    ("root", (0.0, 0.0, 0.0), (0.0, 0.0, 0.22), None, False),
    ("hips", (0.0, 0.0, Z_HIP), (0.0, 0.0, 1.02), "root", False),
    ("spine", (0.0, 0.0, 1.02), (0.0, 0.0, Z_NECK), "hips", True),
    ("neck", (0.0, 0.0, Z_NECK), (0.0, 0.0, 1.54), "spine", True),
    ("head", (0.0, 0.0, 1.54), (0.0, 0.0, 1.82), "neck", True),
]

for side, sign in (("L", 1.0), ("R", -1.0)):
    BONES += [
        (f"upper_arm.{side}", (sign * ARM_X, 0.0, Z_SHOULDER),
         (sign * ELBOW_X, 0.0, Z_SHOULDER), "spine", False),
        (f"forearm.{side}", (sign * ELBOW_X, 0.0, Z_SHOULDER),
         (sign * WRIST_X, 0.0, Z_SHOULDER), f"upper_arm.{side}", True),
        (f"hand.{side}", (sign * WRIST_X, 0.0, Z_SHOULDER),
         (sign * 0.80, 0.0, Z_SHOULDER), f"forearm.{side}", True),
    ]
    BONES += [
        (f"thigh.{side}", (sign * LEG_X, 0.0, Z_HIP),
         (sign * LEG_X, 0.0, Z_KNEE), "hips", False),
        (f"shin.{side}", (sign * LEG_X, 0.0, Z_KNEE),
         (sign * LEG_X, 0.0, Z_ANKLE), f"thigh.{side}", True),
        (f"foot.{side}", (sign * LEG_X, 0.0, Z_ANKLE),
         (sign * LEG_X, -0.17, 0.05), f"shin.{side}", True),
    ]

BONE_SEGMENTS = {name: (Vector(head), Vector(tail)) for name, head, tail, _p, _c in BONES}

# --------------------------------------------------------------------------
# Animation: bone -> [(frame, (rot_x_deg, rot_y_deg, rot_z_deg)), ...]
#
# Bone-local axes follow Blender's roll-0 basis:
#   arms (pointing along +/-X): local X rotation raises the arm on both sides
#   legs (pointing down)     : +local X swings the foot backwards
#   head/spine (pointing up) : +local X nods forward, +local Y yaws
# --------------------------------------------------------------------------

ANIMATION = {
    "upper_arm.R": [(1, (78.0, 0.0, 0.0)), (49, (78.0, 0.0, 0.0))],
    "forearm.R": [(1, (-18.0, 0.0, 0.0)), (13, (22.0, 0.0, 0.0)),
                  (25, (-18.0, 0.0, 0.0)), (37, (22.0, 0.0, 0.0)),
                  (49, (-18.0, 0.0, 0.0))],
    "upper_arm.L": [(1, (12.0, 0.0, 0.0)), (49, (12.0, 0.0, 0.0))],
    "forearm.L": [(1, (-6.0, 0.0, 0.0)), (13, (4.0, 0.0, 0.0)),
                  (25, (-6.0, 0.0, 0.0)), (37, (4.0, 0.0, 0.0)),
                  (49, (-6.0, 0.0, 0.0))],
    "spine": [(1, (0.0, -3.0, 0.0)), (13, (0.0, 0.0, 0.0)),
              (25, (0.0, 3.0, 0.0)), (37, (0.0, 0.0, 0.0)),
              (49, (0.0, -3.0, 0.0))],
    "head": [(1, (0.0, 5.0, 0.0)), (13, (2.5, 0.0, 0.0)),
             (25, (0.0, -5.0, 0.0)), (37, (-2.5, 0.0, 0.0)),
             (49, (0.0, 5.0, 0.0))],
}

# Vertical bob, expressed in the root bone's local Y (which is world +Z here).
ROOT_BOB = [(1, 0.0), (13, 0.008), (25, 0.0), (37, -0.004), (49, 0.0)]


# --------------------------------------------------------------------------
# Scene helpers
# --------------------------------------------------------------------------

def log(message: str) -> None:
    print(f"[asset-factory] {message}", flush=True)


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    script_args = argv[argv.index("--") + 1:] if "--" in argv else []
    parser = argparse.ArgumentParser(prog="create_character.py")
    parser.add_argument("--out", default="assets/character.glb",
                        help="GLB file to write (relative paths resolve against the CWD)")
    parser.add_argument("--meta", default="", help="optional JSON sidecar with build stats")
    return parser.parse_args(script_args)


def reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = FPS
    scene.frame_start = FRAME_START
    scene.frame_end = FRAME_END
    return scene


def ensure_gltf_addon() -> None:
    if hasattr(bpy.ops.export_scene, "gltf"):
        return
    import addon_utils

    addon_utils.enable("io_scene_gltf2", default_set=False, persistent=True)
    if not hasattr(bpy.ops.export_scene, "gltf"):
        raise RuntimeError("the glTF exporter (io_scene_gltf2) is not available")


# --------------------------------------------------------------------------
# Geometry primitives, all fed into one bmesh
# --------------------------------------------------------------------------

def cone_between(bm: bmesh.types.BMesh, p0, p1, r0: float, r1: float, segments: int = 14):
    """Capped cone whose r0 end sits at p0 and r1 end at p1."""
    start, end = Vector(p0), Vector(p1)
    axis = end - start
    length = axis.length
    if length < 1e-6:
        raise ValueError(f"degenerate segment {p0} -> {p1}")
    rotation = Vector((0.0, 0.0, 1.0)).rotation_difference(axis.normalized()).to_matrix().to_4x4()
    matrix = Matrix.Translation((start + end) * 0.5) @ rotation
    return bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=r0,
        radius2=r1,
        depth=length,
        matrix=matrix,
        calc_uvs=True,
    )


def sphere(bm: bmesh.types.BMesh, center, radius: float, scale=(1.0, 1.0, 1.0),
           u_segments: int = 18, v_segments: int = 12):
    matrix = Matrix.Translation(Vector(center)) @ Matrix.Diagonal(
        Vector((scale[0], scale[1], scale[2], 1.0))
    )
    return bmesh.ops.create_uvsphere(
        bm,
        u_segments=u_segments,
        v_segments=v_segments,
        radius=radius,
        matrix=matrix,
        calc_uvs=True,
    )


def box(bm: bmesh.types.BMesh, center, size):
    matrix = Matrix.Translation(Vector(center)) @ Matrix.Diagonal(
        Vector((size[0], size[1], size[2], 1.0))
    )
    return bmesh.ops.create_cube(bm, size=1.0, matrix=matrix, calc_uvs=True)


class PartBuilder:
    """Accumulates labelled shells into a single bmesh."""

    def __init__(self) -> None:
        self.bm = bmesh.new()
        self.parts: list[dict] = []

    def add(self, name: str, build, material: str, bones: list[str], smooth: bool = True) -> None:
        before = set(self.bm.faces)
        build()
        self.bm.faces.ensure_lookup_table()
        new_faces = [face for face in self.bm.faces if face not in before]
        if not new_faces:
            raise RuntimeError(f"part '{name}' produced no geometry")

        material_index = MATERIAL_INDEX[material]
        for face in new_faces:
            face.material_index = material_index
            face.smooth = smooth

        verts = {vert for face in new_faces for vert in face.verts}
        self.parts.append({
            "name": name,
            "bones": bones,
            "verts": list(verts),
            "faces": new_faces,
            "smooth": smooth,
        })
        log(f"  part {name:<14} {len(verts):>4} verts  {len(new_faces):>4} faces  material={material}")

    def finish(self) -> list[dict]:
        self.bm.normal_update()
        self.bm.verts.index_update()
        for part in self.parts:
            part["vert_indices"] = [vert.index for vert in part["verts"]]
            part["face_count"] = len(part["faces"])
        return self.parts


def build_body() -> tuple[bpy.types.Object, list[dict]]:
    """Build the whole character mesh and return (object, part metadata)."""
    builder = PartBuilder()

    # --- torso stack: pelvis, waist, chest -------------------------------
    builder.add("pelvis",
                lambda: cone_between(builder.bm, (0, 0, 0.70), (0, 0, Z_WAIST), 0.145, 0.155),
                "Pants", ["hips", "spine", "thigh.L", "thigh.R"])
    builder.add("waist",
                lambda: cone_between(builder.bm, (0, 0, Z_WAIST), (0, 0, Z_CHEST), 0.155, 0.172),
                "Shirt", ["spine", "hips", "neck"])
    builder.add("chest",
                lambda: cone_between(builder.bm, (0, 0, Z_CHEST), (0, 0, 1.45), 0.172, 0.176),
                "Shirt", ["spine", "neck", "upper_arm.L", "upper_arm.R"])

    # --- head and neck ---------------------------------------------------
    builder.add("neck",
                lambda: cone_between(builder.bm, (0, 0, 1.42), (0, 0, 1.56), 0.052, 0.048, segments=12),
                "Skin", ["neck", "head", "spine"])
    builder.add("head",
                lambda: sphere(builder.bm, (0, 0, Z_HEAD), HEAD_RADIUS, scale=(1.0, 1.06, 1.14)),
                "Skin", ["head", "neck"])
    for side, sign in (("L", 1.0), ("R", -1.0)):
        builder.add(f"eye.{side}",
                    lambda sign=sign: sphere(builder.bm, (sign * 0.052, -0.128, 1.695), 0.026,
                                             scale=(1.0, 0.7, 1.0), u_segments=10, v_segments=8),
                    "Eyes", ["head"])

    # --- arms (T-pose: straight out along +/-X) --------------------------
    for side, sign in (("L", 1.0), ("R", -1.0)):
        def shoulder(sign=sign):
            sphere(builder.bm, (sign * ARM_X, 0, Z_SHOULDER), 0.062, scale=(1.0, 0.95, 0.95))

        builder.add(f"shoulder.{side}", shoulder, "Shirt",
                    [f"upper_arm.{side}", "spine"])

        def upper_arm(sign=sign):
            cone_between(builder.bm, (sign * 0.16, 0, Z_SHOULDER),
                         (sign * ELBOW_X, 0, Z_SHOULDER), 0.055, 0.045)

        builder.add(f"upper_arm.{side}", upper_arm, "Shirt",
                    [f"upper_arm.{side}", f"forearm.{side}", "spine"])

        def forearm(sign=sign):
            cone_between(builder.bm, (sign * ELBOW_X, 0, Z_SHOULDER),
                         (sign * WRIST_X, 0, Z_SHOULDER), 0.045, 0.034)

        builder.add(f"forearm.{side}", forearm, "Skin",
                    [f"forearm.{side}", f"upper_arm.{side}", f"hand.{side}"])

        def hand(sign=sign):
            sphere(builder.bm, (sign * HAND_X, 0, Z_SHOULDER), 0.05,
                   scale=(1.25, 0.85, 0.95), u_segments=12, v_segments=8)

        builder.add(f"hand.{side}", hand, "Skin",
                    [f"hand.{side}", f"forearm.{side}"])

    # --- legs ------------------------------------------------------------
    for side, sign in (("L", 1.0), ("R", -1.0)):
        def thigh(sign=sign):
            cone_between(builder.bm, (sign * LEG_X, 0, Z_HIP), (sign * LEG_X, 0, Z_KNEE),
                         0.088, 0.068)

        builder.add(f"thigh.{side}", thigh, "Pants",
                    [f"thigh.{side}", "hips", f"shin.{side}"])

        def shin(sign=sign):
            cone_between(builder.bm, (sign * LEG_X, 0, Z_KNEE), (sign * LEG_X, 0, Z_ANKLE),
                         0.062, 0.045)

        builder.add(f"shin.{side}", shin, "Pants",
                    [f"shin.{side}", f"thigh.{side}", f"foot.{side}"])

        def foot(sign=sign):
            box(builder.bm, (sign * LEG_X, -0.06, 0.05), (0.11, 0.26, 0.10))

        builder.add(f"foot.{side}", foot, "Boots",
                    [f"foot.{side}", f"shin.{side}"], smooth=False)

    parts = builder.finish()

    mesh = bpy.data.meshes.new("CharacterMesh")
    builder.bm.to_mesh(mesh)
    builder.bm.free()
    mesh.validate(verbose=False)
    mesh.update()

    obj = bpy.data.objects.new("Character", mesh)
    for name, colour, roughness, metallic in MATERIALS:
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = colour
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        material.diffuse_color = colour
        mesh.materials.append(material)

    bpy.context.scene.collection.objects.link(obj)
    return obj, parts


# --------------------------------------------------------------------------
# Armature and skinning
# --------------------------------------------------------------------------

def build_armature() -> bpy.types.Object:
    armature = bpy.data.armatures.new("CharacterRig")
    arm_obj = bpy.data.objects.new("CharacterArmature", armature)
    bpy.context.scene.collection.objects.link(arm_obj)

    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for name, head, tail, parent, connected in BONES:
            bone = armature.edit_bones.new(name)
            bone.head = Vector(head)
            bone.tail = Vector(tail)
            bone.roll = 0.0
            if parent is not None:
                bone.parent = armature.edit_bones[parent]
                bone.use_connect = connected
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    arm_obj.show_in_front = True
    log(f"  armature: {len(armature.bones)} bones")
    return arm_obj


def point_segment_distance(point: Vector, start: Vector, end: Vector) -> float:
    axis = end - start
    length_sq = axis.dot(axis)
    if length_sq < 1e-12:
        return (point - start).length
    t = max(0.0, min(1.0, (point - start).dot(axis) / length_sq))
    return (point - (start + axis * t)).length


def vertex_weights(point: Vector, bone_names: list[str], power: float = 4.0,
                   epsilon: float = 0.015, max_influences: int = 3,
                   prune: float = 0.05) -> dict[str, float]:
    scored = []
    for name in bone_names:
        start, end = BONE_SEGMENTS[name]
        distance = point_segment_distance(point, start, end)
        scored.append((name, 1.0 / ((distance + epsilon) ** power)))

    scored.sort(key=lambda pair: pair[1], reverse=True)
    scored = scored[:max_influences]
    total = sum(weight for _name, weight in scored)
    if total <= 0.0:
        return {scored[0][0]: 1.0}

    weights = {name: weight / total for name, weight in scored}
    weights = {name: weight for name, weight in weights.items() if weight >= prune}
    total = sum(weights.values())
    return {name: weight / total for name, weight in weights.items()}


def skin(mesh_obj: bpy.types.Object, arm_obj: bpy.types.Object, parts: list[dict]) -> None:
    bone_names = {name for part in parts for name in part["bones"]}
    groups = {name: mesh_obj.vertex_groups.new(name=name) for name in sorted(bone_names)}

    for part in parts:
        for index in part["vert_indices"]:
            point = mesh_obj.data.vertices[index].co
            for name, weight in vertex_weights(point, part["bones"]).items():
                groups[name].add([index], weight, "REPLACE")

    modifier = mesh_obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm_obj
    modifier.use_vertex_groups = True
    mesh_obj.parent = arm_obj

    influences = [len(mesh_obj.data.vertices[i].groups)
                  for i in range(len(mesh_obj.data.vertices))]
    log(f"  skinning: {len(groups)} vertex groups, "
        f"max {max(influences)} influences/vertex")
    if min(influences) == 0:
        raise RuntimeError("some vertices ended up with no skin weight")


# --------------------------------------------------------------------------
# Animation
# --------------------------------------------------------------------------

def action_fcurves(action: bpy.types.Action) -> list:
    """F-curves of an action, across Blender's pre- and post-4.4 action models.

    Blender 4.4 introduced slotted, layered actions. `Action.fcurves` remains a
    compatibility accessor for single-slot actions, but it raises once an action
    has more than one slot, so fall back to walking layers -> strips -> channelbags.
    """
    try:
        curves = list(action.fcurves)
        if curves:
            return curves
    except (AttributeError, RuntimeError):
        pass

    curves = []
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                curves.extend(bag.fcurves)
    return curves


def animate(arm_obj: bpy.types.Object) -> bpy.types.Action:
    for bone_name, keys in ANIMATION.items():
        pose_bone = arm_obj.pose.bones[bone_name]
        pose_bone.rotation_mode = "QUATERNION"
        for frame, (rx, ry, rz) in keys:
            pose_bone.rotation_quaternion = Euler(
                (math.radians(rx), math.radians(ry), math.radians(rz)), "XYZ"
            ).to_quaternion()
            pose_bone.keyframe_insert(data_path="rotation_quaternion", frame=frame)

    root = arm_obj.pose.bones["root"]
    for frame, offset in ROOT_BOB:
        root.location = (0.0, offset, 0.0)
        root.keyframe_insert(data_path="location", frame=frame)

    action = arm_obj.animation_data.action
    action.name = "IdleWave"
    action.use_fake_user = True
    log(f"  action '{action.name}': {len(action_fcurves(action))} curves, "
        f"frames {FRAME_START}-{FRAME_END}")
    return action


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------

def export_glb(path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)

    bpy.ops.export_scene.gltf(
        filepath=path,
        export_format="GLB",
        use_selection=False,
        use_visible=False,
        export_yup=True,
        export_apply=False,
        export_normals=True,
        export_texcoords=True,
        export_tangents=False,
        export_materials="EXPORT",
        export_cameras=False,
        export_lights=False,
        export_extras=True,
        # rig
        export_skins=True,
        export_influence_nb=4,
        export_all_influences=False,
        export_def_bones=False,
        export_leaf_bone=False,
        export_rest_position_armature=True,
        export_armature_object_remove=False,
        # animation
        export_animations=True,
        export_animation_mode="ACTIONS",
        export_frame_range=True,
        export_frame_step=1,
        export_force_sampling=True,
        export_anim_slide_to_zero=True,
        export_optimize_animation_size=False,
        export_anim_single_armature=True,
        export_reset_pose_bones=True,
        export_bake_animation=False,
    )


def describe(mesh_obj: bpy.types.Object, arm_obj: bpy.types.Object,
             action: bpy.types.Action, path: str) -> dict:
    mesh = mesh_obj.data
    triangles = sum(len(poly.vertices) - 2 for poly in mesh.polygons)
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()

    return {
        "generator": "asset-factory/prototype-01",
        "blender": bpy.app.version_string,
        "file": os.path.basename(path),
        "bytes": size,
        "sha256": digest,
        "mesh": {
            "name": mesh_obj.name,
            "vertices": len(mesh.vertices),
            "polygons": len(mesh.polygons),
            "triangles": triangles,
        },
        "armature": {
            "name": arm_obj.name,
            "bones": len(arm_obj.data.bones),
            "bone_names": [bone.name for bone in arm_obj.data.bones],
        },
        "animation": {
            "name": action.name,
            "fcurves": len(action_fcurves(action)),
            "frame_start": FRAME_START,
            "frame_end": FRAME_END,
            "fps": FPS,
            "duration_seconds": round((FRAME_END - FRAME_START) / FPS, 4),
        },
        "materials": [material.name for material in mesh.materials],
    }


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main() -> int:
    args = parse_args()
    out_path = os.path.abspath(args.out)

    log("resetting scene")
    scene = reset_scene()
    ensure_gltf_addon()
    log(f"blender {bpy.app.version_string}")

    log("building geometry")
    mesh_obj, parts = build_body()

    log("building armature")
    arm_obj = build_armature()

    log("skinning")
    skin(mesh_obj, arm_obj, parts)

    log("animating")
    action = animate(arm_obj)
    scene.frame_set(FRAME_START)

    log("validating scene before export")
    if len(mesh_obj.data.vertices) == 0:
        raise RuntimeError("mesh has no vertices")
    if len(mesh_obj.data.materials) == 0:
        raise RuntimeError("mesh has no materials")
    if len(arm_obj.data.bones) == 0:
        raise RuntimeError("armature has no bones")
    if len(action_fcurves(action)) == 0:
        raise RuntimeError("action has no curves")

    log(f"exporting {out_path}")
    export_glb(out_path)

    if not os.path.exists(out_path):
        raise RuntimeError(f"exporter reported success but {out_path} is missing")
    if os.path.getsize(out_path) < 2048:
        raise RuntimeError(f"{out_path} is suspiciously small ({os.path.getsize(out_path)} bytes)")

    stats = describe(mesh_obj, arm_obj, action, out_path)
    log(f"wrote {stats['bytes']} bytes, sha256 {stats['sha256']}")
    log(f"  {stats['mesh']['vertices']} verts / {stats['mesh']['triangles']} tris / "
        f"{stats['armature']['bones']} bones / {len(stats['materials'])} materials")

    if args.meta:
        meta_path = os.path.abspath(args.meta)
        os.makedirs(os.path.dirname(meta_path), exist_ok=True)
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(stats, handle, indent=2)
            handle.write("\n")
        log(f"wrote {meta_path}")

    return 0


if __name__ == "__main__":
    # Blender exits 0 even when a --python script raises, so failures must be
    # turned into a non-zero exit explicitly (the workflow also passes
    # --python-exit-code 1 as a belt-and-braces measure).
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        log(f"FAILED: {exc}")
        sys.exit(1)
