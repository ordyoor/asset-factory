#!/usr/bin/env python3
"""Structural validation for the factory's GLB output.

Reads the binary glTF container by hand (no Blender, no glTF library, no
network) and fails loudly if the asset is not a usable, skinned, animated,
textured-by-material model. Designed to run on a plain GitHub-hosted runner
with the system Python.

    python3 tools/validate_glb.py assets/character.glb

Exit codes: 0 valid, 1 invalid, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys

GLB_MAGIC = 0x46546C67          # 'glTF'
CHUNK_JSON = 0x4E4F534A         # 'JSON'
CHUNK_BIN = 0x004E4942          # 'BIN\0'
GLTF_VERSION = 2

MIN_BYTES = 2048
MIN_VERTICES = 100
MIN_TRIANGLES = 100
MIN_JOINTS = 4
MIN_ANIMATION_SECONDS = 0.2


class ValidationError(Exception):
    pass


def read_glb(path: str) -> tuple[dict, bytes]:
    if not os.path.isfile(path):
        raise ValidationError(f"{path} does not exist")
    size = os.path.getsize(path)
    if size < MIN_BYTES:
        raise ValidationError(f"{path} is only {size} bytes, expected at least {MIN_BYTES}")

    with open(path, "rb") as handle:
        data = handle.read()

    if len(data) < 12:
        raise ValidationError("file is shorter than a GLB header")

    magic, version, declared_length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise ValidationError(f"bad magic 0x{magic:08X}, expected 0x{GLB_MAGIC:08X} (not a GLB)")
    if version != GLTF_VERSION:
        raise ValidationError(f"glTF version {version}, expected {GLTF_VERSION}")
    if declared_length != len(data):
        raise ValidationError(
            f"header declares {declared_length} bytes but file has {len(data)}"
        )

    json_chunk = None
    bin_chunk = b""
    offset = 12
    index = 0
    while offset + 8 <= len(data):
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + chunk_length > len(data):
            raise ValidationError(f"chunk {index} runs past the end of the file")
        payload = data[offset:offset + chunk_length]
        offset += chunk_length
        if index == 0:
            if chunk_type != CHUNK_JSON:
                raise ValidationError("first chunk is not JSON")
            try:
                json_chunk = json.loads(payload.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise ValidationError(f"JSON chunk is not valid UTF-8: {exc}") from exc
            except json.JSONDecodeError as exc:
                raise ValidationError(f"JSON chunk is not valid JSON: {exc}") from exc
        elif chunk_type == CHUNK_BIN and not bin_chunk:
            bin_chunk = payload
        index += 1

    if json_chunk is None:
        raise ValidationError("no JSON chunk found")
    if offset != len(data):
        raise ValidationError(f"{len(data) - offset} trailing bytes after the last chunk")
    return json_chunk, bin_chunk


def accessor(gltf: dict, index: int, what: str) -> dict:
    accessors = gltf.get("accessors", [])
    if not 0 <= index < len(accessors):
        raise ValidationError(f"{what} references accessor {index} of {len(accessors)}")
    return accessors[index]


def check_meshes(gltf: dict) -> dict:
    meshes = gltf.get("meshes", [])
    if not meshes:
        raise ValidationError("no meshes: geometry is empty")

    vertices = 0
    triangles = 0
    primitives = 0
    for mesh_index, mesh in enumerate(meshes):
        for prim_index, primitive in enumerate(mesh.get("primitives", [])):
            where = f"mesh {mesh_index} primitive {prim_index}"
            attributes = primitive.get("attributes", {})
            if "POSITION" not in attributes:
                raise ValidationError(f"{where} has no POSITION attribute")
            position = accessor(gltf, attributes["POSITION"], f"{where} POSITION")
            count = int(position.get("count", 0))
            if count <= 0:
                raise ValidationError(f"{where} has an empty POSITION accessor")
            if "min" not in position or "max" not in position:
                raise ValidationError(f"{where} POSITION accessor lacks min/max bounds")
            extent = [abs(float(b) - float(a)) for a, b in zip(position["min"], position["max"])]
            if max(extent) <= 1e-5:
                raise ValidationError(f"{where} geometry is degenerate (zero extent)")
            if "indices" not in primitive:
                raise ValidationError(f"{where} is not indexed; triangle count is unreliable")
            indices = accessor(gltf, primitive["indices"], f"{where} indices")
            index_count = int(indices.get("count", 0))
            mode = primitive.get("mode", 4)
            if mode != 4:
                raise ValidationError(f"{where} uses draw mode {mode}, expected TRIANGLES (4)")
            if index_count % 3 != 0:
                raise ValidationError(f"{where} index count {index_count} is not a multiple of 3")

            vertices += count
            triangles += index_count // 3
            primitives += 1

    if vertices < MIN_VERTICES:
        raise ValidationError(f"only {vertices} vertices, expected at least {MIN_VERTICES}")
    if triangles < MIN_TRIANGLES:
        raise ValidationError(f"only {triangles} triangles, expected at least {MIN_TRIANGLES}")

    return {"meshes": len(meshes), "primitives": primitives,
            "vertices": vertices, "triangles": triangles}


def check_skin(gltf: dict) -> dict:
    skins = gltf.get("skins", [])
    if not skins:
        raise ValidationError("no skins: the mesh is not bound to an armature")

    max_joints = 0
    skinned_meshes = 0
    for skin in skins:
        joints = skin.get("joints", [])
        if not joints:
            raise ValidationError("a skin has no joints")
        max_joints = max(max_joints, len(joints))
        if "inverseBindMatrices" not in skin:
            raise ValidationError("a skin has no inverseBindMatrices")

    for mesh in gltf.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            attributes = primitive.get("attributes", {})
            if "JOINTS_0" not in attributes or "WEIGHTS_0" not in attributes:
                raise ValidationError("a primitive lacks JOINTS_0/WEIGHTS_0 skinning attributes")
            joints = accessor(gltf, attributes["JOINTS_0"], "JOINTS_0")
            weights = accessor(gltf, attributes["WEIGHTS_0"], "WEIGHTS_0")
            if joints.get("count") != weights.get("count"):
                raise ValidationError("JOINTS_0 and WEIGHTS_0 counts differ")
            skinned_meshes += 1

    if max_joints < MIN_JOINTS:
        raise ValidationError(f"largest skin has {max_joints} joints, expected at least {MIN_JOINTS}")

    return {"skins": len(skins), "joints": max_joints, "skinned_primitives": skinned_meshes}


def check_animations(gltf: dict) -> dict:
    animations = gltf.get("animations", [])
    if not animations:
        raise ValidationError("no animations: nothing to play")

    names = []
    total_channels = 0
    duration = 0.0
    rotation_channels = 0

    for animation in animations:
        channels = animation.get("channels", [])
        samplers = animation.get("samplers", [])
        if not channels:
            raise ValidationError("an animation has no channels")
        if not samplers:
            raise ValidationError("an animation has no samplers")
        names.append(animation.get("name", "<unnamed>"))
        total_channels += len(channels)

        for channel in channels:
            if channel.get("target", {}).get("path") == "rotation":
                rotation_channels += 1
            sampler_index = channel.get("sampler")
            if sampler_index is None or not 0 <= sampler_index < len(samplers):
                raise ValidationError("an animation channel references a missing sampler")

        for sampler in samplers:
            times = accessor(gltf, sampler["input"], "animation input")
            if "max" in times and times["max"]:
                duration = max(duration, float(times["max"][0]))

    if rotation_channels == 0:
        raise ValidationError("no rotation channels: the skeleton is not animated")
    if duration < MIN_ANIMATION_SECONDS:
        raise ValidationError(
            f"longest clip is {duration:.3f}s, expected at least {MIN_ANIMATION_SECONDS}s"
        )

    return {"animations": len(animations), "names": names,
            "channels": total_channels, "duration_seconds": round(duration, 4)}


def check_materials(gltf: dict) -> dict:
    materials = gltf.get("materials", [])
    if not materials:
        raise ValidationError("no materials")

    names = []
    pbr = 0
    for material in materials:
        names.append(material.get("name", "<unnamed>"))
        if "pbrMetallicRoughness" in material:
            pbr += 1
    if pbr == 0:
        raise ValidationError("no material uses pbrMetallicRoughness")

    for mesh in gltf.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            if "material" not in primitive:
                raise ValidationError("a primitive has no material assigned")

    return {"materials": len(materials), "names": names, "pbr": pbr}


def check_scene(gltf: dict) -> dict:
    nodes = gltf.get("nodes", [])
    if not nodes:
        raise ValidationError("no nodes")
    scenes = gltf.get("scenes", [])
    if not scenes:
        raise ValidationError("no scenes")
    if gltf.get("asset", {}).get("version") != "2.0":
        raise ValidationError("asset.version is not 2.0")

    roots = scenes[gltf.get("scene", 0)].get("nodes", [])
    if not roots:
        raise ValidationError("the default scene has no root nodes")

    return {"nodes": len(nodes), "roots": len(roots),
            "generator": gltf.get("asset", {}).get("generator", "unknown")}


def validate(path: str) -> dict:
    gltf, bin_chunk = read_glb(path)
    report = {"file": os.path.basename(path), "bytes": os.path.getsize(path)}
    report["scene"] = check_scene(gltf)
    report["geometry"] = check_meshes(gltf)
    report["skin"] = check_skin(gltf)
    report["animation"] = check_animations(gltf)
    report["material"] = check_materials(gltf)
    report["bin_chunk_bytes"] = len(bin_chunk)
    report["extensions_used"] = gltf.get("extensionsUsed", [])
    if not bin_chunk:
        raise ValidationError("no BIN chunk: buffer data is missing")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="validate_glb.py")
    parser.add_argument("glb", help="path to the .glb file")
    parser.add_argument("--json", default="", help="write the report here as JSON")
    parser.add_argument("--quiet", action="store_true", help="only print problems")
    args = parser.parse_args()

    try:
        report = validate(args.glb)
    except ValidationError as exc:
        print(f"[validate] FAIL {args.glb}: {exc}", file=sys.stderr)
        return 1
    except (OSError, struct.error, KeyError, TypeError, ValueError) as exc:
        print(f"[validate] FAIL {args.glb}: unreadable GLB ({exc})", file=sys.stderr)
        return 1

    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")

    if not args.quiet:
        geometry = report["geometry"]
        skin = report["skin"]
        animation = report["animation"]
        material = report["material"]
        print(f"[validate] OK {report['file']} ({report['bytes']} bytes)")
        print(f"[validate]   geometry : {geometry['vertices']} verts, "
              f"{geometry['triangles']} tris, {geometry['primitives']} primitives")
        print(f"[validate]   skin     : {skin['skins']} skin(s), {skin['joints']} joints")
        print(f"[validate]   animation: {animation['animations']} clip(s) "
              f"{animation['names']}, {animation['duration_seconds']}s, "
              f"{animation['channels']} channels")
        print(f"[validate]   materials: {material['materials']} {material['names']}")
        print(f"[validate]   generator: {report['scene']['generator']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
