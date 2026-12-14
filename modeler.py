"""A tiny 3D modeller: turns a design made of simple shapes into a mesh,
draws it, and saves it for 3D printing or Blender.

Coordinates: X is right, Y is UP, Z is toward the FRONT. Units are metres.
A design is a dictionary with a "parts" list; each part looks like

    {"label": "left wing", "shape": "wedge", "pos": [1, 0.5, -0.4],
     "size": [1.8, 0.1, 1.4], "rot": [0, -20, 0], "color": "#c0c8d0",
     "mirror_x": true}

shapes: box, sphere (any ellipsoid), cylinder, cone, pyramid, wedge, torus.
size is the full width (x), height (y) and depth (z) of the part. "taper"
(0 to 1) narrows a cylinder toward its top. "mirror_x" adds the matching
part on the other side, so symmetric designs only describe one half.
"""

import math
import re
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SHAPES = ("box", "sphere", "cylinder", "cone", "pyramid", "wedge", "torus")
DEFAULT_COLOR = "#8a9bb0"
MAX_PARTS = 140


# --------------------------------------------------------------- cleaning

def _hex(value, fallback=DEFAULT_COLOR):
    text = str(value or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        return text.lower()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", text):
        return "#" + "".join(c * 2 for c in text[1:]).lower()
    return fallback


def _vec(value, default, low, high, length=3):
    try:
        numbers = [float(x) for x in list(value)[:length]]
    except (TypeError, ValueError):
        return list(default)
    if len(numbers) != length or any(not math.isfinite(x) for x in numbers):
        return list(default)
    return [min(high, max(low, x)) for x in numbers]


def clean_design(raw):
    """Make sure a design is safe to build. Raises ValueError if it is unusable."""
    if not isinstance(raw, dict) or not isinstance(raw.get("parts"), list):
        raise ValueError("the design has no parts")

    parts = []
    for item in raw["parts"][:MAX_PARTS]:
        if not isinstance(item, dict):
            continue
        shape = str(item.get("shape", "box")).lower().strip()
        shape = {"ellipsoid": "sphere", "ball": "sphere", "frustum": "cylinder",
                 "prism": "wedge", "cube": "box", "ring": "torus"}.get(shape, shape)
        if shape not in SHAPES:
            shape = "box"
        taper = item.get("taper", 0.0 if shape == "cone" else 1.0)
        try:
            taper = min(1.0, max(0.0, float(taper)))
        except (TypeError, ValueError):
            taper = 1.0
        parts.append({
            "label": str(item.get("label") or shape)[:40],
            "shape": shape,
            "pos": _vec(item.get("pos"), (0, 0, 0), -200, 200),
            "size": _vec(item.get("size"), (1, 1, 1), 0.005, 200),
            "rot": _vec(item.get("rot"), (0, 0, 0), -720, 720),
            "color": _hex(item.get("color")),
            "taper": taper,
            "mirror_x": bool(item.get("mirror_x", False)),
        })

    if len(parts) < 3:
        raise ValueError("the design has too few usable parts")

    def text_list(key, limit=8, width=160):
        value = raw.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [str(v).strip()[:width] for v in value if str(v).strip()][:limit]

    return {
        "name": str(raw.get("name") or "Untitled design")[:60].strip(),
        "tagline": str(raw.get("tagline") or "")[:140].strip(),
        "description": str(raw.get("description") or "")[:600].strip(),
        "dimensions": str(raw.get("dimensions") or "")[:120].strip(),
        "features": text_list("features"),
        "materials": text_list("materials"),
        "build_steps": text_list("build_steps", 8, 220),
        "parts": parts,
    }


# -------------------------------------------------------------- primitives

def _rotation(rx, ry, rz):
    rx, ry, rz = math.radians(rx), math.radians(ry), math.radians(rz)
    cx, sx, cy, sy, cz, sz = (math.cos(rx), math.sin(rx), math.cos(ry),
                              math.sin(ry), math.cos(rz), math.sin(rz))
    rot_x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    rot_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rot_z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rot_z @ rot_y @ rot_x


def _orient(verts, faces, reference):
    """Flip triangles so they face away from `reference` (a point, or one per face)."""
    tri = verts[faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    centroid = tri.mean(axis=1)
    inward = ((centroid - reference) * normal).sum(axis=1) < 0
    out = faces.copy()
    out[inward] = out[inward][:, ::-1]
    return out


def _box():
    v = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)], float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    f = np.array([t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])
    return v, _orient(v, f, np.zeros(3))


def _sphere(stacks, slices):
    verts = [[0, .5, 0]]
    for i in range(1, stacks):
        phi = math.pi * i / stacks
        for j in range(slices):
            theta = 2 * math.pi * j / slices
            verts.append([.5 * math.sin(phi) * math.cos(theta), .5 * math.cos(phi),
                          .5 * math.sin(phi) * math.sin(theta)])
    verts.append([0, -.5, 0])
    verts = np.array(verts, float)
    faces, last = [], len(verts) - 1
    for j in range(slices):
        faces.append((0, 1 + j, 1 + (j + 1) % slices))
    for i in range(stacks - 2):
        for j in range(slices):
            a = 1 + i * slices + j
            b = 1 + i * slices + (j + 1) % slices
            c, d = a + slices, b + slices
            faces += [(a, c, d), (a, d, b)]
    base = 1 + (stacks - 2) * slices
    for j in range(slices):
        faces.append((last, base + (j + 1) % slices, base + j))
    f = np.array(faces)
    return verts, _orient(verts, f, np.zeros(3))


def _frustum(sides, taper, radius=.5, offset=0.0):
    bottom = [[radius * math.cos(2 * math.pi * k / sides + offset), -.5,
               radius * math.sin(2 * math.pi * k / sides + offset)] for k in range(sides)]
    verts, faces = list(bottom), []
    if taper < 1e-3:  # a point on top
        verts.append([0, .5, 0])
        apex = len(verts) - 1
        faces += [(k, (k + 1) % sides, apex) for k in range(sides)]
    else:
        verts += [[x * taper, .5, z * taper] for x, _, z in bottom]
        for k in range(sides):
            a, b = k, (k + 1) % sides
            faces += [(a, b, sides + b), (a, sides + b, sides + a)]
        verts.append([0, .5, 0])
        top = len(verts) - 1
        faces += [(sides + k, sides + (k + 1) % sides, top) for k in range(sides)]
    verts.append([0, -.5, 0])
    center = len(verts) - 1
    faces += [(k, (k + 1) % sides, center) for k in range(sides)]
    v, f = np.array(verts, float), np.array(faces)
    # the shape is convex: face away from its middle
    return v, _orient(v, f, np.zeros(3))


def _wedge():
    v = np.array([[x, y, z] for x in (-.5, .5) for (y, z) in ((-.5, -.5), (-.5, .5), (.5, .5))], float)
    f = np.array([(0, 1, 2), (3, 5, 4), (0, 3, 4), (0, 4, 1), (1, 4, 5), (1, 5, 2), (0, 2, 5), (0, 5, 3)])
    return v, _orient(v, f, np.array([0, -.1, .1]))


def _torus(major_steps, minor_steps):
    big, small = .375, .125
    verts = []
    for i in range(major_steps):
        u = 2 * math.pi * i / major_steps
        for j in range(minor_steps):
            w = 2 * math.pi * j / minor_steps
            ring = big + small * math.cos(w)
            verts.append([ring * math.cos(u), .5 * math.sin(w), ring * math.sin(u)])
    verts = np.array(verts, float)
    faces = []
    for i in range(major_steps):
        for j in range(minor_steps):
            a = i * minor_steps + j
            b = i * minor_steps + (j + 1) % minor_steps
            c = ((i + 1) % major_steps) * minor_steps + j
            d = ((i + 1) % major_steps) * minor_steps + (j + 1) % minor_steps
            faces += [(a, c, d), (a, d, b)]
    f = np.array(faces)
    centroid = verts[f].mean(axis=1)
    flat = np.stack([centroid[:, 0], np.zeros(len(f)), centroid[:, 2]], axis=1)
    ring_point = flat / np.maximum(np.linalg.norm(flat, axis=1, keepdims=True), 1e-9) * big
    return verts, _orient(verts, f, ring_point)


def _shape(name, taper, detail):
    stacks, slices, sides = {2: (12, 18, 20), 1: (9, 12, 14), 0: (6, 8, 8)}[detail]
    if name == "box":
        return _box()
    if name == "sphere":
        return _sphere(stacks, slices)
    if name == "cylinder":
        return _frustum(sides, taper)
    if name == "cone":
        return _frustum(sides, min(taper, 0.0) if taper < 1 else 0.0)
    if name == "pyramid":
        return _frustum(4, 0.0, radius=.5 * math.sqrt(2), offset=math.pi / 4)
    if name == "wedge":
        return _wedge()
    return _torus(slices, max(6, slices // 2))


# ------------------------------------------------------------------- mesh

class Mesh:
    def __init__(self, verts, faces, face_part, part_colors, labels):
        self.verts = verts.astype(np.float64)
        self.faces = faces.astype(np.int64)
        self.face_part = face_part
        self.part_colors = np.array(part_colors, float) / 255.0
        self.labels = labels
        low, high = self.verts.min(axis=0), self.verts.max(axis=0)
        self.center = (low + high) / 2
        self.radius = max(float(np.linalg.norm(high - low)) / 2, 1e-6)
        self.ymin = float(low[1])
        self.size = high - low
        tri = self.verts[self.faces]
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        length = np.linalg.norm(normal, axis=1, keepdims=True)
        self.normals = normal / np.maximum(length, 1e-12)
        self.colors = self.part_colors[face_part]

        # Where each part is, so whole parts can be drawn back-to-front.
        part_of_vertex = np.zeros(len(self.verts), dtype=np.int64)
        part_of_vertex[self.faces.ravel()] = np.repeat(face_part, 3)
        count = len(part_colors)
        sums = np.stack([np.bincount(part_of_vertex, self.verts[:, k], count) for k in range(3)], axis=1)
        self.part_centers = sums / np.maximum(np.bincount(part_of_vertex, minlength=count), 1)[:, None]

    @property
    def triangles(self):
        return len(self.faces)


def build(design):
    """Turn a cleaned design into a Mesh."""
    parts = design["parts"]
    detail = 2 if len(parts) <= 40 else 1 if len(parts) <= 80 else 0
    all_v, all_f, face_part, colors, labels = [], [], [], [], []
    offset = 0

    def add(verts, faces, color, label):
        nonlocal offset
        all_v.append(verts)
        all_f.append(faces + offset)
        face_part.extend([len(colors)] * len(faces))
        colors.append(color)
        labels.append(label)
        offset += len(verts)

    for part in parts:
        local_v, local_f = _shape(part["shape"], part["taper"], detail)
        scaled = local_v * np.array(part["size"])
        verts = scaled @ _rotation(*part["rot"]).T + np.array(part["pos"])
        rgb = [int(part["color"][i:i + 2], 16) for i in (1, 3, 5)]
        add(verts, local_f, rgb, part["label"])
        if part["mirror_x"] and abs(part["pos"][0]) > 1e-6:
            add(verts * np.array([-1, 1, 1]), local_f[:, ::-1], rgb, part["label"] + " (mirror)")

    return Mesh(np.vstack(all_v), np.vstack(all_f), np.array(face_part), colors, labels)


# ---------------------------------------------------------------- drawing

_background_cache = {}


def _background(width, height):
    key = (width, height)
    if key not in _background_cache:
        top, bottom = np.array([2, 5, 10]), np.array([10, 30, 48])
        ramp = np.linspace(0, 1, height)[:, None, None]
        column = (top + (bottom - top) * ramp).astype(np.uint8)
        _background_cache[key] = Image.fromarray(np.repeat(column, width, axis=1), "RGB")
    return _background_cache[key].copy()


def _camera(yaw, pitch):
    yaw, pitch = math.radians(yaw), math.radians(pitch)
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    rot_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rot_x = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    return rot_x @ rot_y


def render(mesh, yaw=35.0, pitch=18.0, zoom=1.0, size=(760, 560), supersample=1):
    """Draw the mesh. Returns a PIL image."""
    width, height = size[0] * supersample, size[1] * supersample
    image = _background(width, height)
    draw = ImageDraw.Draw(image)

    zoom = min(2.2, max(0.4, zoom))
    dist = 3.2 / zoom
    focal = 0.40 * min(width, height) * 3.2
    cam = _camera(yaw, pitch)
    top = height * 0.54

    def project(points):
        depth = dist - points[:, 2]
        scale = focal / np.maximum(depth, 0.05)
        return width / 2 + points[:, 0] * scale, top - points[:, 1] * scale

    # floor grid, so the model doesn't float in space
    floor_y = (mesh.ymin - mesh.center[1]) / mesh.radius
    line_color = (24, 58, 82)
    steps = np.linspace(-1.6, 1.6, 9)
    for s in steps:
        for a, b in (((s, floor_y, -1.6), (s, floor_y, 1.6)), ((-1.6, floor_y, s), (1.6, floor_y, s))):
            pts = np.array([a, b]) @ cam.T
            xs, ys = project(pts)
            draw.line([(xs[0], ys[0]), (xs[1], ys[1])], fill=line_color, width=max(1, supersample))

    v = ((mesh.verts - mesh.center) / mesh.radius) @ cam.T
    normals = mesh.normals @ cam.T
    tri = v[mesh.faces]
    centroid = tri.mean(axis=1)
    to_camera = np.array([0.0, 0.0, dist]) - centroid
    visible = np.where((normals * to_camera).sum(axis=1) > 0)[0]

    # Draw whole parts far to near. The visible faces of one solid part never
    # hide each other, so only the parts need sorting (faces break ties).
    part_depth = dist - (((mesh.part_centers - mesh.center) / mesh.radius) @ cam.T)[:, 2]
    primary = part_depth[mesh.face_part[visible]]
    secondary = dist - centroid[visible, 2]
    order = visible[np.lexsort((-secondary, -primary))]

    light = np.array([-0.45, 0.75, 0.55])
    light /= np.linalg.norm(light)
    shade = 0.30 + 0.70 * np.clip(normals @ light, 0, 1)
    rgb = np.clip(mesh.colors * shade[:, None], 0, 1) * 255
    xs, ys = project(v)
    xs, ys = xs.tolist(), ys.tolist()
    faces, colors = mesh.faces.tolist(), rgb.astype(int).tolist()

    for index in order.tolist():
        a, b, c = faces[index]
        fill = tuple(colors[index])
        draw.polygon([(xs[a], ys[a]), (xs[b], ys[b]), (xs[c], ys[c])], fill=fill, outline=fill)

    if supersample > 1:
        image = image.resize(size, Image.LANCZOS)
    return image


def save_png(mesh, path, size=(1000, 750), yaw=35.0, pitch=18.0):
    render(mesh, yaw, pitch, 1.0, size, supersample=2).save(path)


# ----------------------------------------------------------------- export

def export_obj(mesh, folder, stem="model"):
    """Wavefront OBJ + MTL: opens in Windows 3D Viewer, Blender and most tools."""
    folder = Path(folder)
    with (folder / f"{stem}.mtl").open("w", encoding="utf-8") as mtl:
        for index, color in enumerate(mesh.part_colors):
            mtl.write(f"newmtl part{index}\nKd {color[0]:.3f} {color[1]:.3f} {color[2]:.3f}\n\n")
    with (folder / f"{stem}.obj").open("w", encoding="utf-8") as obj:
        obj.write(f"# NICO design\nmtllib {stem}.mtl\n")
        for x, y, z in mesh.verts:
            obj.write(f"v {x:.5f} {y:.5f} {z:.5f}\n")
        current = None
        for face, part in zip(mesh.faces, mesh.face_part):
            if part != current:
                current = part
                label = re.sub(r"[^A-Za-z0-9_]+", "_", mesh.labels[part])
                obj.write(f"g {label}\nusemtl part{part}\n")
            a, b, c = (int(i) + 1 for i in face)
            obj.write(f"f {a} {b} {c}\n")
    return folder / f"{stem}.obj"


def export_stl(mesh, folder, stem="model", longest_mm=150.0):
    """Binary STL scaled so the longest side is `longest_mm`: ready for a 3D printer."""
    scale = longest_mm / max(float(mesh.size.max()), 1e-9)
    low = mesh.verts.min(axis=0)
    verts = (mesh.verts - low) * scale
    verts[:, 0] -= verts[:, 0].max() / 2  # centre on x and z, sit on y = 0
    verts[:, 2] -= verts[:, 2].max() / 2
    path = Path(folder) / f"{stem}.stl"
    with path.open("wb") as file:
        file.write(b"NICO design".ljust(80, b" "))
        file.write(struct.pack("<I", mesh.triangles))
        for face, normal in zip(mesh.faces, mesh.normals):
            file.write(struct.pack("<3f", *normal))
            for index in face:
                file.write(struct.pack("<3f", *verts[index]))
            file.write(b"\x00\x00")
    return path
