"""Runs inside Blender (started by clean_models.py, not by hand):
    blender.exe -b --factory-startup --python blender_clean_worker.py -- jobs.json

jobs.json: {"jobs": [{"src", "out", "pics", "mode": "clean"|"strip", "type"}...], "max_tris": 200000, "max_tex": 2048}
For each job it writes <out> (a GLB) and 4 PNG pictures (<pics>_0..3.png), plus a report
line in <jobs.json>.results.jsonl.

mode "strip" (Edit pile): finds the mannequin / body / character parts and deletes them.
mode "clean" (kept models): one mesh, centred, scaled to 1 unit, very heavy meshes cut down,
textures no bigger than max_tex, nothing else changed.
"""
import json
import math
import sys
import time
import traceback

import bmesh
import bpy
from mathutils import Vector

BODY_WORDS = ["body", "skin", "mannequin", "manikin", "dummy", "avatar", "head", "face", "hand", "hands", "arm",
              "arms", "leg", "legs", "foot", "feet", "eye", "eyes", "eyelash", "eyebrow", "teeth", "tongue",
              "hair", "nail", "nails", "torso", "neck", "genesis", "metahuman", "base mesh", "basemesh",
              "character", "human", "female body", "male body", "lashes", "cornea", "iris", "pupil", "mouth",
              "ear", "ears", "finger", "fingers", "mesh_body", "bodymesh", "doll", "statue", "patung",
              "manekin", "maniqui", "maniquí", "manichino", "schaufensterpuppe", "puppe", "dressform", "dress form",
              "busto", "bust", "figure", "model body", "avatar body", "male", "female", "man", "woman", "girl",
              "boy", "dummy body", "base body", "basebody", "baseman", "basewoman", "dummymesh"]
# Words that look like body words but name a garment part.
NOT_BODY = ["sleeve", "collar", "neckline", "cuff", "hood", "headband", "armor", "armour", "glove", "shoe", "boot",
            "button", "zip", "pocket", "strap", "lining", "cloth", "fabric", "shirt", "jacket", "dress", "pant",
            "skirt", "coat", "vest", "hat", "cap", "helmet", "sock", "front", "back", "panel", "ribbing", "rib",
            "hem", "yoke", "placket", "binding", "seam", "trim", "pattern", "piece", "sweater", "hoodie", "jersey",
            "blouse", "top", "bottom", "shorts", "trouser", "jean", "belt", "bag", "scarf", "tie", "apron", "robe",
            "kimono", "gown", "suit", "overall", "uniform", "tshirt", "t shirt", "tee"]


def wordy(text):
    import re
    return " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "


def looks_like_body(name):
    w = wordy(name)
    if any(f" {x} " in w or f" {x}s " in w for x in NOT_BODY):
        return False
    return any(f" {x} " in w for x in BODY_WORDS)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def tri_count(objs):
    n = 0
    for o in objs:
        for p in o.data.polygons:
            n += len(p.vertices) - 2
    return n


def world_bbox(objs):
    lo = Vector((1e18, 1e18, 1e18))
    hi = Vector((-1e18, -1e18, -1e18))
    for o in objs:
        for c in o.bound_box:
            v = o.matrix_world @ Vector(c)
            lo = Vector((min(lo.x, v.x), min(lo.y, v.y), min(lo.z, v.z)))
            hi = Vector((max(hi.x, v.x), max(hi.y, v.y), max(hi.z, v.z)))
    return lo, hi


def import_glb(path):
    bpy.ops.import_scene.gltf(filepath=path)
    # Keep the rest pose: drop armatures / shape keys, keep the meshes where they are.
    for o in meshes():
        for m in list(o.modifiers):
            if m.type == "ARMATURE":
                o.modifiers.remove(m)
        if o.data.shape_keys:
            o.shape_key_clear()
    for o in meshes():
        names, p = [], o.parent
        while p is not None:
            names.append(p.name)
            p = p.parent
        o["parent_names"] = " | ".join(names)
    for o in list(bpy.context.scene.objects):
        if o.type != "MESH":
            # Unparent children (keeping their place), then delete the non-mesh object.
            for ch in list(o.children):
                mw = ch.matrix_world.copy()
                ch.parent = None
                ch.matrix_world = mw
            bpy.data.objects.remove(o, do_unlink=True)


def join_all():
    objs = meshes()
    if not objs:
        return None
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.data = o.data.copy() if o.data.users > 1 else o.data  # make instanced meshes single-user
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if len(objs) > 1:
        bpy.ops.object.join()
    return bpy.context.view_layer.objects.active


def is_closed(bm):
    return all(e.is_manifold for e in bm.edges) and len(bm.edges) > 0


def strip_body(report):
    """Delete the parts that look like a body / mannequin. Returns True if something was removed."""
    removed = []
    # 1) Whole objects or materials with body-ish names.
    for o in list(meshes()):
        parents = [x for x in str(o.get("parent_names", "")).split(" | ") if x]
        # Only the nearest 2 parents: higher ones are often the whole scene ("Sketchfab_model").
        if looks_like_body(o.name) or looks_like_body(o.data.name) or any(looks_like_body(x) for x in parents[:2]):
            removed.append(o.name)
            bpy.data.objects.remove(o, do_unlink=True)
            continue
        # Faces using a body-ish material (skin, body...) inside a mixed object.
        bad = [i for i, s in enumerate(o.material_slots) if s.material and looks_like_body(s.material.name)]
        if bad and len(bad) < len(o.material_slots):
            bm = bmesh.new()
            bm.from_mesh(o.data)
            faces = [f for f in bm.faces if f.material_index in bad]
            if faces:
                bmesh.ops.delete(bm, geom=faces, context="FACES")
                bm.to_mesh(o.data)
                removed.append(f"{o.name} (material {', '.join(o.material_slots[i].material.name for i in bad)})")
            bm.free()
        elif bad:
            removed.append(o.name)
            bpy.data.objects.remove(o, do_unlink=True)
    if removed:
        report["removed"] = removed
        report["how"] = "names"
        return bool(meshes())
    # 2) Turned off: guessing "the big solid part" deleted real garments in testing (thick shorts),
    #    so with no body-like names we leave the model alone for you to edit by hand.
    report["why"] = "no parts named like a body/mannequin (edit it by hand)"
    return False
    # (old guess, kept for reference) split into loose parts, delete the biggest closed (solid) part
    #    if it is tall and in the middle (a mannequin / body), plus closed parts inside it.
    obj = join_all()
    if obj is None or tri_count([obj]) > 600000:
        report["why"] = "no body-like names and too heavy to split"
        return False
    lo, hi = world_bbox([obj])
    size = hi - lo
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    # Sketchfab files are split along texture seams: join those first, or nothing ever looks solid.
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=max(size.length, 1e-9) * 1e-4)
    bm.faces.ensure_lookup_table()
    seen, parts = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, part = [f], []
        seen.add(f.index)
        while stack:
            cur = stack.pop()
            part.append(cur)
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        stack.append(nf)
        parts.append(part)
        if len(parts) > 3000:
            break
    info = []
    for part in parts:
        vs = {v for f in part for v in f.verts}
        plo = Vector((min(v.co.x for v in vs), min(v.co.y for v in vs), min(v.co.z for v in vs)))
        phi = Vector((max(v.co.x for v in vs), max(v.co.y for v in vs), max(v.co.z for v in vs)))
        edges = {e for f in part for e in f.edges}
        open_edges = sum(1 for e in edges if len(e.link_faces) < 2)
        closed = open_edges <= 0.03 * max(len(edges), 1)  # a mannequin may be open at the neck or bottom
        info.append((part, plo, phi, closed, len(part)))
    big = [p for p in info if p[3] and (p[2].z - p[1].z) >= 0.5 * size.z]
    if not big or len(info) < 2:
        bm.free()
        report["why"] = "couldn't find a solid body-like part"
        return False
    body = max(big, key=lambda p: (p[2] - p[1]).length)
    blo, bhi = body[1], body[2]
    centre = (lo + hi) / 2
    bc = (blo + bhi) / 2
    if abs(bc.x - centre.x) > 0.25 * size.x + 1e-6 or abs(bc.y - centre.y) > 0.25 * size.y + 1e-6:
        bm.free()
        report["why"] = "biggest solid part isn't in the middle"
        return False
    kill = [body]
    for p in info:  # small closed parts fully inside the body's box (eyes, teeth...)
        if p is not body and p[3] and all(blo[i] <= p[1][i] and p[2][i] <= bhi[i] for i in range(3)) \
                and p[4] < body[4] * 0.2:
            kill.append(p)
    faces = [f for p in kill for f in p[0]]
    if len(faces) >= len(bm.faces) * 0.97:
        bm.free()
        report["why"] = "the solid part is the whole model"
        return False
    bmesh.ops.delete(bm, geom=faces, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    report["removed"] = [f"{len(kill)} solid part(s), {sum(p[4] for p in kill)} faces"]
    report["how"] = "solid part"
    return True


def clean(job, opt, report):
    obj = join_all()
    if obj is None:
        raise RuntimeError("no mesh")
    # Remove loose vertices/edges, merge exact doubles.
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bm.to_mesh(obj.data)
    bm.free()
    tris = tri_count([obj])
    report["tris_before"] = tris
    if tris > opt["max_tris"]:
        m = obj.modifiers.new("cut", "DECIMATE")
        m.ratio = opt["max_tris"] / tris
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=m.name)
    report["tris"] = tri_count([obj])
    lo, hi = world_bbox([obj])
    size = hi - lo
    report["dims"] = [round(size.x, 4), round(size.y, 4), round(size.z, 4)]
    s = 1.0 / max(size.x, size.y, size.z, 1e-9)
    report["scale"] = s
    centre = (lo + hi) / 2
    obj.location -= centre
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    obj.scale = (s, s, s)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    # Textures.
    tex = []
    for img in bpy.data.images:
        if img.type != "IMAGE":
            continue
        w, h = img.size
        if w == 0 or h == 0:
            tex.append({"name": img.name, "missing": True})
            continue
        t = {"name": img.name, "size": [w, h]}
        if max(w, h) > opt["max_tex"]:
            k = opt["max_tex"] / max(w, h)
            img.scale(max(1, round(w * k)), max(1, round(h * k)))
            img.pack()
            t["resized"] = list(img.size)
        tex.append(t)
    report["textures"] = tex
    report["missing_textures"] = sum(1 for t in tex if t.get("missing"))


def render_pics(base):
    scene = bpy.context.scene
    objs = meshes()
    if not objs:
        return
    lo, hi = world_bbox(objs)
    centre = (lo + hi) / 2
    radius = max((hi - lo).length / 2, 1e-6)
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.display.shading.show_backface_culling = False
    scene.render.resolution_x = scene.render.resolution_y = 320
    scene.render.film_transparent = False
    if scene.world is None:
        scene.world = bpy.data.worlds.new("w")
    scene.display.shading.background_type = "VIEWPORT"
    scene.display.shading.background_color = (0.82, 0.82, 0.82)
    scene.render.image_settings.file_format = "PNG"
    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = radius * 2.1
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    # Same 4 views as the review page: front, 3/4, side, back. glTF front (+Z) is Blender -Y.
    views = [(0, 12), (40, 22), (90, 10), (180, 12)]
    for k, (az, el) in enumerate(views):
        a, e = math.radians(az), math.radians(el)
        d = Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
        cam.location = centre + d * radius * 4
        cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam_data.clip_end = radius * 10
        scene.render.filepath = f"{base}_{k}.png"
        bpy.ops.render.render(write_still=True)


def main():
    path = sys.argv[sys.argv.index("--") + 1]
    spec = json.load(open(path, encoding="utf-8"))
    out = open(path + ".results.jsonl", "a", encoding="utf-8")
    for job in spec["jobs"]:
        t0 = time.time()
        report = {"uid": job["uid"], "mode": job["mode"], "ok": False}
        try:
            reset()
            import_glb(job["src"])
            if not meshes():
                raise RuntimeError("no mesh in the file")
            if job["mode"] == "pics":
                render_pics(job["pics"])
                report["ok"] = True
                out.write(json.dumps({**report, "secs": round(time.time() - t0, 1)}) + "\n")
                out.flush()
                continue
            if job["mode"] == "strip":
                if not strip_body(report):
                    report.setdefault("why", "nothing removed")
                    raise RuntimeError(report["why"])
            clean(job, spec, report)
            bpy.ops.export_scene.gltf(filepath=job["out"], export_format="GLB", use_selection=False,
                                      export_apply=True, export_yup=True)
            render_pics(job["pics"])
            report["ok"] = True
        except Exception as exc:  # noqa: BLE001
            report["error"] = f"{type(exc).__name__}: {exc}"[:300]
            if "why" not in report:
                report["trace"] = traceback.format_exc()[-600:]
        report["secs"] = round(time.time() - t0, 1)
        out.write(json.dumps(report) + "\n")
        out.flush()
    out.close()


main()
