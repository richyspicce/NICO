"""Ready-made designs NICO uses when the AI can't be reached (and as examples)."""

SPACESHIP = {
    "name": "Aurora Dart", "tagline": "A fast two-engine scout ship",
    "description": "A sleek scout spacecraft with swept wings, a glass cockpit and twin ion engines.",
    "dimensions": "about 5.4 m long and 3.6 m wide",
    "features": ["Twin ion engines", "Swept delta wings", "Panoramic cockpit canopy", "Retractable landing legs"],
    "materials": ["Titanium-alloy hull", "Ceramic heat tiles", "Tempered glass canopy"],
    "build_steps": ["Cut the fuselage from a cardboard tube or foam", "Shape the nose from a paper cone",
                    "Add card wings angled back", "Glue on two small tubes as engines", "Paint and add a clear dome"],
    "parts": [
        {"label": "fuselage", "shape": "cylinder", "pos": [0, 0.6, 0], "size": [0.9, 3.2, 0.9], "rot": [90, 0, 0], "color": "#c9d2dc"},
        {"label": "nose cone", "shape": "cone", "pos": [0, 0.6, 2.2], "size": [0.9, 1.3, 0.9], "rot": [90, 0, 0], "color": "#e8edf2"},
        {"label": "cockpit", "shape": "sphere", "pos": [0, 1.0, 0.9], "size": [0.62, 0.5, 1.1], "color": "#35c5ee"},
        {"label": "wing", "shape": "wedge", "pos": [1.25, 0.5, -0.5], "size": [1.7, 0.1, 1.9], "rot": [0, 0, 0], "color": "#8fa3b8", "mirror_x": True},
        {"label": "wing tip", "shape": "box", "pos": [2.05, 0.5, -1.25], "size": [0.12, 0.14, 0.7], "color": "#e84a4a", "mirror_x": True},
        {"label": "engine", "shape": "cylinder", "pos": [0.55, 0.4, -1.9], "size": [0.5, 0.9, 0.5], "rot": [90, 0, 0], "color": "#5b6672", "mirror_x": True},
        {"label": "flame", "shape": "cone", "pos": [0.55, 0.4, -2.65], "size": [0.4, 0.8, 0.4], "rot": [-90, 0, 0], "color": "#ff9d2e", "mirror_x": True},
        {"label": "tail fin", "shape": "wedge", "pos": [0, 1.25, -1.2], "size": [0.1, 0.9, 1.0], "rot": [0, 180, 0], "color": "#e84a4a"},
        {"label": "stripe", "shape": "box", "pos": [0, 0.62, 0.2], "size": [0.94, 0.12, 0.8], "color": "#35c5ee"},
        {"label": "landing leg", "shape": "cylinder", "pos": [0.35, -0.1, 0.4], "size": [0.1, 0.7, 0.1], "color": "#3a4350", "mirror_x": True},
        {"label": "landing pad", "shape": "cylinder", "pos": [0.35, -0.45, 0.4], "size": [0.4, 0.08, 0.4], "color": "#3a4350", "mirror_x": True},
    ],
}

ROBOT = {
    "name": "Scout-9", "tagline": "A friendly helper robot",
    "description": "A compact two-armed helper robot with a glowing visor, built to carry small loads.",
    "dimensions": "about 1.4 m tall",
    "features": ["Glowing visor display", "Two grabbing arms", "Stable wide feet", "Chest control panel"],
    "materials": ["Aluminium frame", "ABS plastic shell", "Rubber foot pads"],
    "build_steps": ["Build the torso from a box", "Add a smaller box for the head", "Attach tubes as arms and legs",
                    "Fix the feet to the legs", "Paint the visor and add LEDs"],
    "parts": [
        {"label": "torso", "shape": "box", "pos": [0, 0.85, 0], "size": [0.7, 0.7, 0.4], "color": "#e0a030"},
        {"label": "chest panel", "shape": "box", "pos": [0, 0.9, 0.21], "size": [0.4, 0.3, 0.04], "color": "#2b3a4a"},
        {"label": "button", "shape": "sphere", "pos": [0.1, 0.95, 0.24], "size": [0.08, 0.08, 0.08], "color": "#3ee08f"},
        {"label": "waist", "shape": "cylinder", "pos": [0, 0.45, 0], "size": [0.4, 0.15, 0.3], "color": "#4a5560"},
        {"label": "neck", "shape": "cylinder", "pos": [0, 1.27, 0], "size": [0.15, 0.1, 0.15], "color": "#4a5560"},
        {"label": "head", "shape": "box", "pos": [0, 1.5, 0], "size": [0.5, 0.36, 0.38], "color": "#d8dde3"},
        {"label": "visor", "shape": "box", "pos": [0, 1.52, 0.2], "size": [0.4, 0.14, 0.04], "color": "#35c5ee"},
        {"label": "antenna", "shape": "cylinder", "pos": [0.12, 1.78, 0], "size": [0.03, 0.2, 0.03], "color": "#4a5560"},
        {"label": "antenna tip", "shape": "sphere", "pos": [0.12, 1.9, 0], "size": [0.07, 0.07, 0.07], "color": "#ff5a5a"},
        {"label": "shoulder", "shape": "sphere", "pos": [0.46, 1.1, 0], "size": [0.22, 0.22, 0.22], "color": "#4a5560", "mirror_x": True},
        {"label": "arm", "shape": "cylinder", "pos": [0.5, 0.8, 0], "size": [0.14, 0.55, 0.14], "color": "#d8dde3", "mirror_x": True},
        {"label": "hand", "shape": "sphere", "pos": [0.5, 0.48, 0], "size": [0.2, 0.2, 0.2], "color": "#e0a030", "mirror_x": True},
        {"label": "leg", "shape": "cylinder", "pos": [0.17, 0.22, 0], "size": [0.16, 0.4, 0.16], "color": "#d8dde3", "mirror_x": True},
        {"label": "foot", "shape": "box", "pos": [0.17, 0.04, 0.06], "size": [0.26, 0.08, 0.38], "color": "#3a4350", "mirror_x": True},
    ],
}

CAR = {
    "name": "Savannah Runner", "tagline": "A rugged little electric buggy",
    "description": "A lightweight electric buggy with big wheels for rough roads and a bright open cabin.",
    "dimensions": "about 3.6 m long and 1.9 m wide",
    "features": ["Electric motor", "Big off-road wheels", "Roll bar", "Solar roof panel"],
    "materials": ["Steel tube frame", "Recycled plastic body", "Rubber tyres"],
    "build_steps": ["Build a flat base from wood", "Mount four wheels on axles", "Add the body shell",
                    "Fix a roll bar frame", "Add a small solar panel on top"],
    "parts": [
        {"label": "body", "shape": "box", "pos": [0, 0.65, 0], "size": [1.6, 0.5, 3.4], "color": "#d9462f"},
        {"label": "hood", "shape": "wedge", "pos": [0, 0.98, 1.2], "size": [1.5, 0.25, 1.0], "rot": [0, 180, 0], "color": "#d9462f"},
        {"label": "seat", "shape": "box", "pos": [0.4, 1.05, -0.2], "size": [0.5, 0.5, 0.5], "color": "#2b3a4a", "mirror_x": True},
        {"label": "windshield", "shape": "box", "pos": [0, 1.35, 0.65], "size": [1.4, 0.55, 0.06], "rot": [-20, 0, 0], "color": "#7fd6f0"},
        {"label": "roll bar", "shape": "cylinder", "pos": [0.7, 1.45, -0.9], "size": [0.08, 1.2, 0.08], "color": "#3a4350", "mirror_x": True},
        {"label": "roof", "shape": "box", "pos": [0, 2.05, -0.15], "size": [1.6, 0.06, 1.7], "color": "#f2c230"},
        {"label": "front wheel", "shape": "cylinder", "pos": [0.95, 0.45, 1.1], "size": [0.9, 0.35, 0.9], "rot": [0, 0, 90], "color": "#22262b", "mirror_x": True},
        {"label": "rear wheel", "shape": "cylinder", "pos": [0.95, 0.45, -1.1], "size": [0.9, 0.35, 0.9], "rot": [0, 0, 90], "color": "#22262b", "mirror_x": True},
        {"label": "front hub", "shape": "cylinder", "pos": [1.0, 0.45, 1.1], "size": [0.4, 0.4, 0.4], "rot": [0, 0, 90], "color": "#c9d2dc", "mirror_x": True},
        {"label": "rear hub", "shape": "cylinder", "pos": [1.0, 0.45, -1.1], "size": [0.4, 0.4, 0.4], "rot": [0, 0, 90], "color": "#c9d2dc", "mirror_x": True},
        {"label": "headlight", "shape": "sphere", "pos": [0.5, 0.78, 1.72], "size": [0.28, 0.28, 0.14], "color": "#fff3b0", "mirror_x": True},
        {"label": "bumper", "shape": "box", "pos": [0, 0.5, 1.78], "size": [1.7, 0.14, 0.1], "color": "#3a4350"},
    ],
}

TEMPLATES = {
    "spaceship": (SPACESHIP, ("spaceship", "rocket", "spacecraft", "shuttle", "starship", "ufo", "space ship", "jet", "plane", "aircraft")),
    "robot": (ROBOT, ("robot", "android", "droid", "mech", "humanoid", "cyborg")),
    "car": (CAR, ("car", "vehicle", "truck", "buggy", "automobile", "van", "jeep", "bus")),
}
