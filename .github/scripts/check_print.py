"""Check slice.py's geometry and G-code reading by hand, then slice real parts: check_print.py [OrcaSlicer's path]."""
import contextlib
import io
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1] / "skills/print-airframe/scripts"))
import slice as s  # noqa: E402
from checks import check, failures  # noqa: E402


def box(low, high):
    """Triangles of a box, facing outward."""
    v = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return [t for a, b, c, d in faces for t in ((v[a], v[b], v[c]), (v[a], v[c], v[d]))]


def refused(text, *args, **kwargs):
    """1 if slicing stops with a message containing `text`."""
    try:
        s.run(*args, **kwargs)
    except SystemExit as error:
        return int(text in str(error))
    return 0


# Geometry.
BOX = box((100, 50, 10), (120, 80, 50))
volume, open_edges = s.mesh_facts(BOX)
check("box volume", volume, 20 * 30 * 40)
check("closed box has no open edges", open_edges, 0)
check("a missing triangle leaves three open edges", s.mesh_facts(BOX[1:])[1], 3)
contact, overhang = s.resting(BOX, 10)
check("box area on the bed", contact, 20 * 30)
check("box raised off the bed hangs over", s.resting(BOX, 0)[1], 20 * 30)
turned = s.apply(s.rotation((90, 0, 0)), (1, 2, 3))
for axis, value, expected in zip("xyz", turned, (1, -3, 2)):
    check(f"turned 90 degrees about X, {axis}", value, expected)
back = s.apply(s.transpose(s.rotation((20, 30, 40))), s.apply(s.rotation((20, 30, 40)), (1, 2, 3)))
check("a turn is undone by its transpose", math.dist(back, (1, 2, 3)), 0, 1e-9)

# G-code: 10 mm along X, then a half circle of radius 5, then a skirt and a wipe.
GCODE = """G90
M83
;TYPE:Outer wall
G1 X0 Y0 Z0.2
G1 X10 Y0 E2
G3 X10 Y10 I0 J5 E4
G1 E-1
G1 E1
G1 X9 Y10 E-0.5
;TYPE:Skirt
G1 X50 Y50 E9
; total estimated time: 1h 2m 30s
"""
features, points = s.read_gcode(GCODE)
wall = features["Outer wall"]
check("filament in the wall", wall[0], 6)
check("wall's center of mass, x", wall[1] / wall[0], (2 * 5 + 4 * (10 + 5 * 2 / math.pi)) / 6)
check("wall's center of mass, y", wall[2] / wall[0], (2 * 0 + 4 * 5) / 6)
check("skirt is kept out of the part's extents", max(p[0] for p in points) < 50, 1)
absolute = GCODE.replace("M83", "M82").replace("E4", "E6").split("G1 E-1")[0]
check("absolute extrusion gives the same filament", s.read_gcode(absolute)[0]["Outer wall"][0], 6)
resets = absolute.replace(";TYPE:Outer wall", "G92 E5\n;TYPE:Outer wall").replace("E2", "E7").replace("E6", "E11")
check("an extruder reset is not filament", s.read_gcode(resets)[0]["Outer wall"][0], 6)
# The same half circle the other way round bulges to the other side.
clockwise = s.read_gcode("M83\n;TYPE:Outer wall\nG1 X10 Y0\nG2 X10 Y10 I0 J5 E4\n")[0]["Outer wall"]
check("clockwise arc's center of mass, x", clockwise[1] / clockwise[0], 10 - 5 * 2 / math.pi)
for feature, waste in (("Support", 1), ("Support interface", 1), ("Skirt", 1), ("Brim", 1), ("Prime tower", 1),
                       ("Outer wall", 0), ("Sparse infill", 0), ("Bridge", 0)):
    check(f"'{feature}' is {'left out of' if waste else 'part of'} the airframe", bool(s.WASTE.search(feature)), waste)
check("print time in minutes", s.print_time(GCODE), 62.5)
check("settings match across formats", s.same("5%", "5") and s.same("0.4", "0.40,0.40") and not s.same("2", "3"), 1)

# Profiles: a child overrides its parent, and parts are included.
with tempfile.TemporaryDirectory() as folder:
    index = {}
    for name, body in (("base", {"walls": "2", "infill": "15%"}), ("part", {"speed": "50"}),
                       ("child", {"inherits": "base", "include": "part", "walls": "1"})):
        index[name] = Path(folder) / f"{name}.json"
        index[name].write_text(json.dumps({"name": name} | body))
    profile = s.merged(index, "child", "process")
    check("profile merging", [profile.get(k) for k in ("name", "walls", "infill", "speed")]
          == ["child", "1", "15%", "50"], 1)

if len(sys.argv) > 1:
    orca = {"slicer": "orca", "app": sys.argv[1], "printer": "Bambu Lab P1S 0.4 nozzle",
            "process": "0.20mm Standard @BBL X1C", "filament": "Bambu PLA Basic @BBL X1C", "timeout": 120}
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        s.write_stl(folder / "box.stl", BOX)
        solid = s.run(folder / "box.stl", out=folder / "a", settings=s.shortcuts("orca", 2, 100, False), **orca)
        # The slicer rounds corners and leaves small gaps, so a little under the solid mass.
        check("solid box, grams", solid["mass_g"], 24.0 * 1.26, 0.04)
        for axis, value, expected in zip("xyz", solid["cg_mm"], (110, 65, 30)):
            check(f"solid box, CG {axis}", value, expected)

        subprocess.run([sys.executable, HERE / "tapered_wing.py", folder / "wing.stl", "0.4"], check=True)
        wing = s.run(folder / "wing.stl", out=folder / "b", settings=s.shortcuts("orca", 1, 5, False),
                     rotate=(90, 0, 0), **orca)
        # Expected values are from an earlier run with OrcaSlicer 2.5.5. After an update, check a change by eye first.
        check("wing panel, grams", wing["mass_g"], 28.1, 0.05)
        for axis, value, expected, tolerance in zip("xyz", wing["cg_mm"], (61.2, 91.9, 0), (0.02, 0.02, 0.3)):
            check(f"wing panel on its root, CG {axis}", value, expected, tolerance)
        check("no warnings", len(solid["warnings"] + wing["warnings"]), 0)

        subprocess.run([sys.executable, HERE / "tapered_wing.py", folder / "tall.stl"], check=True)
        check("a part taller than the printer is refused", refused(
            "inside the print volume", folder / "tall.stl", out=folder / "c", rotate=(90, 0, 0), **orca), 1)
        check("an unknown setting is refused", refused(
            "does not know the setting", folder / "box.stl", out=folder / "d", settings={"no_such_key": "1"}, **orca), 1)

        program, profiles = s.find_app("orca", sys.argv[1])
        check("the printer is listed", orca["printer"] in s.list_profiles("orca", program, profiles, "printer", None), 1)
        for kind in ("process", "filament"):
            check(f"the {kind} is listed for it",
                  orca[kind] in s.list_profiles("orca", program, profiles, kind, orca["printer"]), 1)

        # The command line, with two parts: total mass, and CG weighted by mass.
        s.write_stl(folder / "far.stl", box((300, 50, 10), (320, 80, 30)))
        sys.argv = ["slice.py", "--slicer", "orca", "--app", sys.argv[1], "--printer", orca["printer"], "--process",
                    orca["process"], "--filament", orca["filament"], "--walls", "2", "--infill", "100", "--json",
                    "--out", str(folder / "e"), str(folder / "box.stl"), str(folder / "far.stl")]
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            s.main()
        both = json.loads(printed.getvalue())
        check("two parts, grams", both["total_g"], 1.5 * solid["mass_g"], 0.02)
        check("two parts, CG x", both["cg_mm"][0], (2 * 110 + 310) / 3, 0.01)
sys.exit(bool(failures))
