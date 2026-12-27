"""Renders one small 3D picture for each product category, with a transparent background.

    blender --background --python web-src/build_products.py
"""

import math
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parents[1] / "deal_agent" / "web" / "products"
OUT.mkdir(exist_ok=True)


def srgb(value):
    channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels] + [1.0]


def material(color, rough=0.45, metal=0.0, glow=0.0):
    made = bpy.data.materials.new("m")
    made.use_nodes = True
    shader = made.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = srgb(color)
    shader.inputs["Roughness"].default_value = rough
    shader.inputs["Metallic"].default_value = metal
    if glow:
        shader.inputs["Emission Color"].default_value = srgb(color)
        shader.inputs["Emission Strength"].default_value = glow
    return made


def put(obj, mat, bevel=0.0, smooth=True):
    if bevel:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments, mod.limit_method = bevel, 6, "ANGLE"
    obj.data.materials.append(mat)
    if smooth and hasattr(obj.data, "polygons"):
        for polygon in obj.data.polygons:
            polygon.use_smooth = True
        obj.modifiers.new("Normals", "WEIGHTED_NORMAL")
    return obj


def box(size, at, mat, bevel=0.06, turn=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at, rotation=turn)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return put(obj, mat, bevel)


def tube(radius, depth, at, mat, turn=(0, 0, 0), bevel=0.03, top=None):
    bpy.ops.mesh.primitive_cone_add(vertices=64, radius1=radius, radius2=radius if top is None else top, depth=depth, location=at, rotation=turn)
    return put(bpy.context.object, mat, bevel)


def ring(major, minor, at, mat, turn=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=major, minor_radius=minor, location=at, rotation=turn, major_segments=64, minor_segments=20)
    return put(bpy.context.object, mat)


def outline(points, thick, at, mat, bevel=0.06):
    """A flat shape, seen from the side, given thickness and round edges."""
    curve = bpy.data.curves.new("c", "CURVE")
    curve.dimensions, curve.fill_mode, curve.extrude, curve.bevel_depth, curve.bevel_resolution = "2D", "BOTH", thick / 2, bevel, 6
    line = curve.splines.new("BEZIER")
    line.bezier_points.add(len(points) - 1)
    for point, (x, z) in zip(line.bezier_points, points):
        point.co = (x, z, 0)
        point.handle_left_type = point.handle_right_type = "AUTO"
    line.use_cyclic_u, line.resolution_u = True, 16
    obj = bpy.data.objects.new("o", curve)
    obj.rotation_euler, obj.location = (math.pi / 2, 0, 0), at
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    return obj


def phone():
    dark, orange = material("#1D2830", 0.25), material("#FF6B35", 0.35)
    for x, z, turn, back in ((-0.34, 0.92, 0.5, False), (0.52, 0.86, 0.22, True)):
        root = bpy.data.objects.new("root", None)
        bpy.context.collection.objects.link(root)
        parts = [box((0.92, 0.12, 1.8), (0, 0, 0), orange if back else dark, 0.055)]
        if back:
            parts += [box((0.4, 0.05, 0.4), (-0.18, -0.07, 0.6), dark, 0.05), tube(0.085, 0.05, (-0.26, -0.11, 0.68), material("#6E8796", 0.1), (math.pi / 2, 0, 0)),
                      tube(0.085, 0.05, (-0.1, -0.11, 0.52), material("#6E8796", 0.1), (math.pi / 2, 0, 0))]
        else:
            parts += [box((0.82, 0.02, 1.68), (0, -0.062, 0), material("#7CC4F2", 0.2, 0, 0.35), 0.04)]
            for i, color in enumerate(("#FFFFFF", "#F2A900", "#FFFFFF")):
                parts.append(box((0.6, 0.02, 0.3), (0, -0.08, 0.42 - i * 0.42), material(color, 0.5, 0, 0.1), 0.03))
        for part in parts:
            part.parent = root
        root.location, root.rotation_euler = (x, 0.25 if back else -0.1, z), (-0.1, 0, turn)


def laptop():
    silver, dark = material("#C9D3DA", 0.3, 0.3), material("#1D2830", 0.3)
    box((2.3, 1.5, 0.1), (0, 0, 0.06), silver, 0.04)
    box((1.95, 0.72, 0.02), (0, 0.22, 0.12), dark, 0.02)
    for row in range(4):
        for key in range(12):
            box((0.125, 0.12, 0.025), (-0.86 + key * 0.156, 0.48 - row * 0.165, 0.135), material("#3A4A55", 0.5), 0.01)
    box((0.66, 0.42, 0.01), (0, -0.46, 0.115), material("#B4C0C8", 0.3), 0.02)
    lean = math.radians(-16)
    box((2.3, 0.08, 1.5), (0, 0.96, 0.84), silver, 0.04, (lean, 0, 0))
    box((2.12, 0.02, 1.32), (0, 0.915, 0.85), material("#1B6CA8", 0.2, 0, 0.6), 0.02, (lean, 0, 0))
    box((0.9, 0.02, 0.62), (-0.42, 0.89, 0.86), material("#CFE8F8", 0.4, 0, 0.5), 0.03, (lean, 0, 0))
    box((0.62, 0.02, 0.3), (0.5, 0.86, 1.0), material("#F2A900", 0.4, 0, 0.4), 0.03, (lean, 0, 0))


def audio():
    red, dark, soft = material("#D7263D", 0.35), material("#1D2830", 0.4), material("#3A4A55", 0.8)
    ring(0.86, 0.075, (0, 0, 1.02), red, (math.pi / 2, 0, 0))
    box((2.4, 1, 1.1), (0, 0, 0.42), dark, 0).name = "cut"
    cut = bpy.data.objects["cut"]
    band = next(o for o in bpy.data.objects if o.name.startswith("Torus"))
    mod = band.modifiers.new("Cut", "BOOLEAN")
    mod.operation, mod.object = "DIFFERENCE", cut
    cut.hide_render = True
    ring(0.86, 0.035, (0, -0.0, 1.0), dark, (math.pi / 2, 0, 0)).scale = (0.0001, 0.0001, 0.0001)
    for side in (-1, 1):
        box((0.1, 0.16, 0.42), (side * 0.86, 0, 0.9), dark, 0.04)
        tube(0.4, 0.24, (side * 0.86, 0, 0.55), red, (0, math.pi / 2, 0), 0.07)
        tube(0.36, 0.2, (side * 0.7, 0, 0.55), soft, (0, math.pi / 2, 0), 0.08)
        tube(0.2, 0.04, (side * 0.99, 0, 0.55), dark, (0, math.pi / 2, 0), 0.01)


def shoes():
    body, sole, dark = material("#2E8B6F", 0.55), material("#FBFAF7", 0.6), material("#1D2830", 0.6)
    outline([(-1.18, 0.12), (-1.2, 0.3), (0.2, 0.26), (1.24, 0.3), (1.3, 0.14), (0.9, 0.06), (-0.9, 0.05)], 0.56, (0, 0, 0), sole, 0.09)
    outline([(-1.06, 0.36), (-1.1, 0.95), (-0.92, 1.12), (-0.5, 0.98), (-0.12, 1.02), (0.28, 0.72), (0.86, 0.56), (1.12, 0.4), (0.2, 0.34)], 0.42, (0, 0, 0), body, 0.1)
    outline([(-0.96, 0.98), (-0.9, 1.1), (-0.5, 0.99), (-0.16, 1.02), (-0.24, 0.92), (-0.6, 0.86)], 0.34, (0, 0, 0.03), dark, 0.05)
    outline([(-0.72, 0.44), (-0.3, 0.42), (0.34, 0.56), (0.2, 0.62), (-0.28, 0.54), (-0.62, 0.62)], 0.6, (0, 0, 0), sole, 0.02)
    for i in range(4):
        box((0.06, 0.4, 0.05), (0.02 + i * 0.13, 0, 1.03 - i * 0.092), sole, 0.02, (0, 0.62, 0))
    outline([(0.86, 0.36), (1.02, 0.5), (1.2, 0.4), (1.24, 0.34)], 0.5, (0, 0, 0), sole, 0.05)


def kitchen():
    dark, gold, steel = material("#26323A", 0.3), material("#F2A900", 0.35), material("#C9D3DA", 0.25, 0.6)
    tube(0.78, 1.5, (0, 0, 0.82), dark, bevel=0.2, top=0.7)
    tube(0.5, 0.06, (0, 0, 1.58), steel, bevel=0.02)
    tube(0.3, 0.05, (0, -0.42, 1.36), material("#7CC4F2", 0.3, 0, 0.7), (math.radians(68), 0, 0), 0.01)
    box((1.06, 0.4, 0.66), (0, -0.58, 0.62), dark, 0.12)
    box((0.3, 0.42, 0.2), (0, -0.92, 0.72), gold, 0.07)
    box((0.86, 0.03, 0.05), (0, -0.79, 0.96), gold, 0.02)
    for side in (-1, 1):
        tube(0.09, 0.08, (side * 0.45, -0.2, 0.05), steel)


def render(name, build):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build()
    scene = bpy.context.scene
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    scene.collection.objects.link(camera)
    camera.location, camera.data.lens = (3.3, -5.4, 3.3), 62
    camera.rotation_euler = (Vector((0, 0, 0.78)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    for kind, energy, size, at in (("AREA", 420, 3.5, (-3.2, -3.4, 5)), ("AREA", 160, 4, (4.5, -2, 2.5)), ("AREA", 260, 3, (0.5, 4, 4))):
        light = bpy.data.objects.new("light", bpy.data.lights.new("light", kind))
        light.data.energy, light.data.size, light.location = energy, size, at
        light.rotation_euler = (Vector((0, 0, 0.7)) - light.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(light)
    scene.world = bpy.data.worlds.new("world")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.8, 0.88, 1, 1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.55
    scene.render.engine, scene.render.film_transparent = "BLENDER_EEVEE", True
    scene.render.resolution_x, scene.render.resolution_y = 480, 400
    scene.view_settings.view_transform = "Standard"
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode = "WEBP", "RGBA"
    scene.render.image_settings.quality = 88
    scene.render.filepath = str(OUT / f"{name}.webp")
    bpy.ops.render.render(write_still=True)


for name, build in {"phone": phone, "laptop": laptop, "audio": audio, "shoes": shoes, "kitchen": kitchen}.items():
    render(name, build)
