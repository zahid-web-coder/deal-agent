"""Models the street scene in Blender and exports it for the web page.

    blender --background --python web-src/build_street.py

Names matter: the page looks up the nodes "Store_<name>", "Lamp_<name>", "Courier", "Head", "Arm_*", "Wheel_*", "Eye_*",
"Cloud_*" and "Moon", and the materials that change at night: "BulbGlow", "HouseGlow", "City", "CityWindow", "Cloud".
"""

import math
import random
from pathlib import Path

import bpy
from mathutils import Vector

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
GRASS, LEAF = material("Grass", "#8CCB7A"), material("Leaf", "#5DB36B")
METAL, GLASS = material("Metal", "#9AA5AD", 0.35, 0.6), material("Window", "#FFE3A3", 0.3, 0, 0.4)
EYE = material("Eye", "#6FF0FF", 0.3, 0, 3.0)
LEAF_2, HILL = material("Leaf2", "#86C46F"), material("Hill", "#8DBBA0")
CITY, CITY_WINDOW = material("City", "#A9BED0"), material("CityWindow", "#FFE0A0", 0.5, 0, 1.0)
SKY_WINDOW, BULB = material("HouseGlow", "#FFE3A3", 0.3, 0, 0.4), material("BulbGlow", "#FFF0C8", 0.3, 0, 0.4)
CLOUD, MOON, CRATER = material("Cloud", "#FFFFFF", 1.0), material("Moon", "#FFF6DC", 1.0, 0, 0.6), material("Crater", "#E3D6B4", 1.0, 0, 0.45)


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

# ---- The rest of the town, wide enough to fill any screen ----
rng = random.Random(8)
box("Ground", (190, 82, 0.3), (0, 34, -0.15), GRASS, bevel=0)
box("Road", (130, 1.5, 0.05), (0, -2.55, 0.02), PATH, bevel=0)
for i in range(-20, 21):
    box("Dash", (0.7, 0.07, 0.012), (i * 1.7, -2.55, 0.05), WHITE, bevel=0)
for i in range(4):
    box(f"Walk_{i}", (0.7, 0.95, 0.04), ((i - 1.5) * 3.1 + 0.66, -1.4, 0.015), PATH, bevel=0.01)


def tree(x, y, size):
    tube("Trunk", 0.09 * size, 0.8 * size, (x, y, 0.4 * size), WOOD, sides=10, top=0.06 * size)
    ball("Crown", 0.52 * size, (x, y, 1.15 * size), rng.choice((LEAF, LEAF_2)), squash=(1, 1, 1.2), detail=2)


for x in (-7.0, -3.1, 0.0, 3.1, 7.0):
    tree(x, 0.9 if abs(x) < 7 else 0.2, 1)
for side in (-1, 1):
    for x, y, size in ((8.3, 2.6, 1.3), (11.4, 0.4, 1.1), (14.9, 1.0, 1.25), (18.4, 0.2, 1.0), (21.8, 1.2, 1.3), (26, 0.6, 1.2)):
        tree(side * (x + rng.uniform(-0.3, 0.3)), y, size)
for i in range(26):
    tree(rng.uniform(-30, 30), rng.uniform(4.5, 9), rng.uniform(1.1, 1.9))


def house(x, color, roof, wide, high):
    """Neighbours with their lights on. They have no name, because the agent never visits them."""
    wall, top = material("House", color), material("Roof", roof)
    box("House", (wide, 1.8, high), (x, 0.6, high / 2), wall, bevel=0.04)
    rise, half, deep = 0.8, wide / 2 + 0.16, 1.1
    verts = [(-half, -deep, 0), (half, -deep, 0), (half, deep, 0), (-half, deep, 0), (0, -deep, rise), (0, deep, rise)]
    mesh = bpy.data.meshes.new("HouseRoof")
    mesh.from_pydata(verts, [], [(0, 1, 4), (2, 3, 5), (1, 2, 5, 4), (3, 0, 4, 5), (3, 2, 1, 0)])
    obj = bpy.data.objects.new("HouseRoof", mesh)
    obj.location = (x, 0.6, high)
    bpy.context.collection.objects.link(obj)
    finish(obj, top)
    box("HouseDoor", (0.42, 0.06, 0.86), (x, -0.32, 0.43), WOOD, bevel=0.02)
    for side in (-1, 1):
        box("HouseWindow", (0.42, 0.05, 0.46), (x + side * wide * 0.31, -0.31, 0.95), SKY_WINDOW, bevel=0.01)
        box("HouseSill", (0.5, 0.1, 0.05), (x + side * wide * 0.31, -0.34, 0.7), WHITE, bevel=0.01)


for x, color, roof, wide, high in ((9.7, "#F3D9C4", "#B5523B", 2.2, 1.6), (13.1, "#CFE0E8", "#4E6E81", 2.4, 1.9),
                                   (16.7, "#EAD9EE", "#7A5C86", 2.1, 1.55), (20.1, "#DDE8CF", "#5F7F4F", 2.3, 1.8),
                                   (23.9, "#F3E3B8", "#A56A2E", 2.2, 1.6)):
    house(x, color, roof, wide, high)
    house(-x, {"#F3D9C4": "#CFE0E8", "#CFE0E8": "#F3D9C4"}.get(color, color), roof, wide, high)

for x in (-13.95, -10.85, -7.75, -4.65, -1.55, 1.55, 4.65, 7.75, 10.85, 13.95):
    tube("Post", 0.035, 1.5, (x, -3.55, 0.75), DARK, sides=12)
    ball("Bulb", 0.12, (x, -3.55, 1.56), BULB, detail=2)

# A city on the horizon. All of its lit windows are one mesh, so it costs one draw.
spots, x = [], -46.0
while x < 46:
    wide, high, y = rng.uniform(1.8, 3.6), rng.choice((rng.uniform(2.8, 5), rng.uniform(4.5, 8.2))), rng.uniform(30, 36)
    box("Tower", (wide, 1.6, high), (x + wide / 2, y, high / 2), CITY, bevel=0)
    for col in range(int(wide / 0.55)):
        for row in range(int((high - 1) / 0.75)):
            if rng.random() < 0.55:
                spots.append((x + 0.38 + col * 0.55, y - 0.82, 0.9 + row * 0.75))
    x += wide + rng.uniform(0.1, 0.9)
verts, faces = [], []
for cx, cy, cz in spots:
    n = len(verts)
    verts += [(cx - 0.12, cy, cz - 0.17), (cx + 0.12, cy, cz - 0.17), (cx + 0.12, cy, cz + 0.17), (cx - 0.12, cy, cz + 0.17)]
    faces.append((n, n + 1, n + 2, n + 3))
mesh = bpy.data.meshes.new("CityWindows")
mesh.from_pydata(verts, [], faces)
obj = bpy.data.objects.new("CityWindows", mesh)
bpy.context.collection.objects.link(obj)
finish(obj, CITY_WINDOW)
for x, y, wide, high in ((-36, 52, 26, 7), (-9, 58, 32, 10), (21, 54, 27, 8), (46, 52, 24, 10)):
    ball("Hill", 1, (x, y, -0.6), HILL, squash=(wide, 7, high), detail=4)

# The sky. The page places these and moves them.
for i, puffs in enumerate((((0, 0, 1.0), (1.0, -0.12, 0.74), (-1.05, -0.1, 0.7), (0.45, 0.42, 0.66), (1.75, -0.28, 0.46), (-1.75, -0.26, 0.42)),
                           ((0, 0, 0.82), (0.85, 0.1, 0.92), (1.8, -0.1, 0.66), (-0.8, -0.16, 0.54)),
                           ((0, 0, 0.7), (-0.75, -0.08, 0.5), (0.72, -0.06, 0.56), (1.3, -0.2, 0.36)))):
    root = empty(f"Cloud_{i}")
    for px, pz, r in puffs:
        ball("Puff", r, (px, 0, pz), CLOUD, root, (1, 0.8, 0.8), 3)
moon = ball("Moon", 1, (0, 0, 0), MOON, detail=4)
for mx, mz, r in ((-0.3, 0.32, 0.23), (0.34, 0.1, 0.16), (-0.05, -0.36, 0.28), (0.42, -0.42, 0.11), (-0.58, -0.1, 0.12), (0.16, 0.6, 0.12)):
    depth = -math.sqrt(1 - mx * mx - mz * mz)
    crater = tube("Crater", r, 0.03, (mx, depth, mz), CRATER, moon, sides=28)
    crater.rotation_euler = Vector((mx, depth, mz)).to_track_quat("Z", "Y").to_euler()

# Join everything that never moves on its own, one mesh per parent and material. Hundreds of small parts would each cost
# a separate draw, twice with shadows.
groups = {}
for obj in list(bpy.context.scene.objects):
    if obj.type == "MESH" and not obj.name.startswith(("Lamp_", "Moon", "Crater", "Arm_", "Wheel_", "Eye_")):
        groups.setdefault((obj.parent, obj.data.materials[0].name), []).append(obj)
for parts in groups.values():
    if len(parts) > 1:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in parts:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = parts[0]
        bpy.ops.object.join()
print("meshes:", sum(obj.type == "MESH" for obj in bpy.context.scene.objects))

bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=str(OUT), export_format="GLB", export_yup=True, export_apply=True)
print("saved", OUT, OUT.stat().st_size // 1024, "KB")
