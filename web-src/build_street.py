"""Models the street scene in Blender and exports it for the web page.

    blender --background --python web-src/build_street.py

Node names matter: the page looks up "Store_<name>", "Lamp_<name>", "Courier", "Wheel_*" and "Eye_*" to animate them.
"""

import math
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[1] / "deal_agent" / "web" / "street.glb"
bpy.ops.wm.read_factory_settings(use_empty=True)


def srgb(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels] + [1.0]


def material(name, color, rough=0.75, metal=0.0, glow=0.0):
    made = bpy.data.materials.new(name)
    made.use_nodes = True
    shader = made.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = srgb(color)
    shader.inputs["Roughness"].default_value = rough
    shader.inputs["Metallic"].default_value = metal
    if glow:
        shader.inputs["Emission Color"].default_value = srgb(color)
        shader.inputs["Emission Strength"].default_value = glow
    return made


WHITE, WALL = material("White", "#FBFAF7"), material("Wall", "#EFEDE6")
STONE, PATH = material("Stone", "#C9CDD1"), material("Path", "#DDE0E2")
DARK, WOOD = material("Dark", "#263238", 0.5), material("Wood", "#B9835A")
GRASS, LEAF = material("Grass", "#7FB77E"), material("Leaf", "#4F9A63")
METAL, GLASS = material("Metal", "#9AA5AD", 0.35, 0.6), material("Window", "#FFE3A3", 0.3, 0, 0.4)
EYE = material("Eye", "#6FF0FF", 0.3, 0, 3.0)


def finish(obj, mat, parent=None, bevel=0.0, smooth=False):
    if bevel:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments, mod.limit_method = bevel, 3, "ANGLE"
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=mod.name)
    obj.data.materials.append(mat)
    for polygon in obj.data.polygons:
        polygon.use_smooth = smooth
    if parent:
        obj.parent = parent
    return obj


def box(name, size, at, mat, parent=None, bevel=0.04, turn=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at, rotation=turn)
    obj = bpy.context.object
    obj.name, obj.scale = name, size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(obj, mat, parent, bevel)


def tube(name, radius, depth, at, mat, parent=None, turn=(0, 0, 0), sides=32, top=None, bevel=0.0):
    bpy.ops.mesh.primitive_cone_add(vertices=sides, radius1=radius, radius2=radius if top is None else top, depth=depth,
                                    location=at, rotation=turn)
    obj = bpy.context.object
    obj.name = name
    return finish(obj, mat, parent, bevel, smooth=False)


def ball(name, radius, at, mat, parent=None, squash=(1, 1, 1), detail=3):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=detail, radius=radius, location=at)
    obj = bpy.context.object
    obj.name, obj.scale = name, squash
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(obj, mat, parent, smooth=detail > 1)


def empty(name, at=(0, 0, 0)):
    obj = bpy.data.objects.new(name, None)
    obj.location = at
    bpy.context.collection.objects.link(obj)
    return obj


def awning(parent, color, width, y, z, name):
    """Curved stripes, one mesh per stripe, like a market stall."""
    stripes, tint = 8, material(f"Awning_{name}", color, 0.8)
    step = width / stripes
    for i in range(stripes):
        verts, faces, x0 = [], [], -width / 2 + i * step
        rows = 6
        for r in range(rows + 1):
            angle = r / rows * math.pi / 2.3
            out, drop = math.sin(angle) * 0.75, (1 - math.cos(angle)) * 0.75
            verts += [(x0, y - out, z - drop), (x0 + step, y - out, z - drop)]
        for r in range(rows):
            a = r * 2
            faces.append((a, a + 1, a + 3, a + 2))
        last = len(verts)  # the hanging flap at the front edge
        _, fy, fz = verts[-1]
        verts += [(x0, fy, fz - 0.16), (x0 + step / 2, fy, fz - 0.23), (x0 + step, fy, fz - 0.16)]
        faces.append((last - 2, last - 1, last + 2, last + 1, last))
        mesh = bpy.data.meshes.new(f"Stripe_{name}_{i}")
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.collection.objects.link(obj)
        solid = obj.modifiers.new("Solid", "SOLIDIFY")
        solid.thickness = 0.035
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.object.modifier_apply(modifier=solid.name)
        obj.select_set(False)
        finish(obj, tint if i % 2 == 0 else WHITE, parent)


def store(name, color, x, height, sign):
    root = empty(f"Store_{name}")
    tint = material(f"Brand_{name}", color, 0.6)
    box(f"Base_{name}", (2.5, 2.1, 0.14), (0, 0, 0.07), STONE, root, 0.03)
    box(f"Body_{name}", (2.2, 1.7, height), (0, 0.1, 0.14 + height / 2), WALL, root, 0.05)
    box(f"Band_{name}", (2.24, 1.74, 0.16), (0, 0.1, height - 0.1), tint, root, 0.03)
    box(f"Roof_{name}", (2.36, 1.86, 0.12), (0, 0.1, height + 0.2), WHITE, root, 0.03)
    # The window is its own node, so the page can light it up when this store is being checked.
    lamp = box(f"Lamp_{name}", (1.12, 0.05, 0.74), (-0.38, -0.76, 0.85), GLASS.copy(), root, 0.02)
    lamp.data.materials[0].name = f"Glow_{name}"
    box(f"Sill_{name}", (1.24, 0.16, 0.07), (-0.38, -0.8, 0.44), WOOD, root, 0.02)
    for bar in (-0.75, -0.38, -0.01):
        box(f"Bar_{name}", (0.035, 0.05, 0.74), (bar, -0.785, 0.85), WHITE, root, 0)
    box(f"Door_{name}", (0.56, 0.06, 1.12), (0.66, -0.76, 0.72), tint, root, 0.03)
    box(f"Pane_{name}", (0.34, 0.05, 0.46), (0.66, -0.785, 0.94), GLASS, root, 0.02)
    ball(f"Knob_{name}", 0.035, (0.47, -0.82, 0.68), METAL, root, detail=2)
    awning(root, color, 2.3, -0.74, 1.88, name)
    for side in (-1.02, 1.02):
        tube(f"Pot_{name}", 0.13, 0.2, (side, -0.98, 0.24), WOOD, root, sides=16, top=0.17)
        ball(f"Bush_{name}", 0.2, (side, -0.98, 0.46), LEAF, root, (1, 1, 1.1), 2)
    sign(root, tint, height + 0.26)
    root.location = (x, 0, 0)
    return root


def star(root, tint, z):
    verts, sides = [], 10
    for face in (-0.07, 0.07):
        for i in range(sides):
            r, a = (0.42 if i % 2 == 0 else 0.18), math.pi / 2 + i * math.pi / 5
            verts.append((math.cos(a) * r, face, math.sin(a) * r))
    faces = [tuple(range(sides)), tuple(range(2 * sides - 1, sides - 1, -1))]
    faces += [(i, i + sides, (i + 1) % sides + sides, (i + 1) % sides) for i in range(sides)]
    mesh = bpy.data.meshes.new("Star")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Star", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = (0, -0.2, z + 0.4)
    finish(obj, tint, root)


def basket(root, tint, z):
    tube("Basket", 0.28, 0.34, (0, -0.2, z + 0.2), tint, root, sides=24, top=0.42)
    tube("Rim", 0.45, 0.07, (0, -0.2, z + 0.38), WHITE, root, sides=24)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.34, minor_radius=0.035, location=(0, -0.2, z + 0.4),
                                     rotation=(math.pi / 2, 0, 0), major_segments=32, minor_segments=8)
    finish(bpy.context.object, METAL, root, smooth=True)


def chip(root, tint, z):
    for i in range(5):
        for flat in (True, False):
            offset = -0.26 + i * 0.13
            size, at = ((0.86, 0.05, 0.05), (0, -0.2, z + 0.46 + offset)) if flat else ((0.05, 0.05, 0.86), (offset, -0.2, z + 0.46))
            box("Pin", size, at, METAL, root, 0)
    box("Chip", (0.66, 0.16, 0.66), (0, -0.2, z + 0.46), tint, root, 0.04)
    box("Core", (0.3, 0.06, 0.3), (0, -0.29, z + 0.46), WHITE, root, 0.02)


def kettle(root, tint, z):
    ball("Pot", 0.34, (0, -0.2, z + 0.3), tint, root, (1, 1, 0.85))
    ball("Lid", 0.07, (0, -0.2, z + 0.62), WHITE, root, detail=2)
    tube("Spout", 0.09, 0.34, (0.38, -0.2, z + 0.38), tint, root, (0, math.radians(48), 0), 16, 0.05)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.2, minor_radius=0.04, location=(-0.32, -0.2, z + 0.34),
                                     rotation=(math.pi / 2, 0, 0), major_segments=24, minor_segments=8)
    finish(bpy.context.object, WHITE, root, smooth=True)


def courier():
    """The agent: a small robot with a shopping basket. Its parts are separate, so the page can move them."""
    root = empty("Courier")
    orange = material("Courier", "#FF6B35", 0.45)
    box("Torso", (0.44, 0.4, 0.42), (0, 0, 0.42), WHITE, root, 0.1)
    box("Belt", (0.46, 0.42, 0.08), (0, 0, 0.32), orange, root, 0.03)
    head = empty("Head", (0, 0, 0.7))
    head.parent = root
    box("Skull", (0.5, 0.42, 0.34), (0, 0, 0.16), WHITE, head, 0.12)
    box("Face", (0.4, 0.05, 0.2), (0, -0.2, 0.16), DARK, head, 0.05)
    for side in (-1, 1):
        ball(f"Eye_{side}", 0.042, (side * 0.09, -0.23, 0.17), EYE, head, detail=2)
        tube(f"Ear_{side}", 0.08, 0.06, (side * 0.26, 0, 0.16), orange, head, (0, math.pi / 2, 0), 20)
        tube(f"Wheel_{side}", 0.17, 0.1, (side * 0.26, 0, 0.17), DARK, root, (0, math.pi / 2, 0), 28, bevel=0.015)
        box(f"Arm_{side}", (0.08, 0.36, 0.08), (side * 0.27, -0.16, 0.46), orange, root, 0.03)
    tube("Antenna", 0.014, 0.2, (0, 0, 0.42), METAL, head, sides=8)
    ball("Tip", 0.045, (0, 0, 0.54), orange, head, detail=2)
    box("Cart", (0.42, 0.28, 0.05), (0, -0.44, 0.36), METAL, root, 0.01)
    for x, y, w, d in ((0, -0.58, 0.42, 0.03), (0, -0.3, 0.42, 0.03), (-0.2, -0.44, 0.03, 0.28), (0.2, -0.44, 0.03, 0.28)):
        box("Rail", (w, d, 0.16), (x, y, 0.45), METAL, root, 0.008)
    return root


for number, (name, color, height, sign) in enumerate((
        ("NovaKart", "#F2A900", 2.35, star), ("MegaBasket", "#D7263D", 2.65, basket),
        ("TechTown", "#1B6CA8", 2.45, chip), ("DailyDen", "#2E8B6F", 2.3, kettle))):
    store(name, color, (number - 1.5) * 3.1, height, sign)
courier().location = (0, -2.55, 0.06)

box("Ground", (15.2, 6.2, 0.3), (0, -1.0, -0.15), GRASS, bevel=0.12)
box("Road", (15.2, 1.3, 0.05), (0, -2.55, 0.02), PATH, bevel=0.01)
for i in range(4):
    box(f"Walk_{i}", (0.7, 0.95, 0.04), ((i - 1.5) * 3.1 + 0.66, -1.5, 0.015), PATH, bevel=0.01)
for i, x in enumerate((-7.0, -3.1, 0.0, 3.1, 7.0)):
    trunk_y = 0.9 if abs(x) < 7 else 0.2
    tube(f"Trunk_{i}", 0.09, 0.8, (x, trunk_y, 0.4), WOOD, sides=10, top=0.06)
    ball(f"Crown_{i}", 0.52, (x, trunk_y, 1.15), LEAF, squash=(1, 1, 1.2), detail=2)
for i, x in enumerate((-4.65, -1.55, 1.55, 4.65)):
    tube(f"Post_{i}", 0.035, 1.5, (x, -3.55, 0.75), DARK, sides=12)
    ball(f"Bulb_{i}", 0.12, (x, -3.55, 1.56), GLASS, detail=2)

bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=str(OUT), export_format="GLB", export_yup=True, export_apply=True)
print("saved", OUT, OUT.stat().st_size // 1024, "KB")
