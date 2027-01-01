#!/usr/bin/env python3
"""Slice airframe parts and report printed mass, center of gravity, print time and missing thin edges.

    slice.py --slicer bambu --list printer P1S
    slice.py --slicer prusa --printer "Original Prusa MK4S 0.4 nozzle" --list process
    slice.py --slicer orca --printer "Bambu Lab P1S 0.4 nozzle" --process "0.20mm Standard @BBL X1C" \\
        --filament "Bambu PLA Basic @BBL X1C" --walls 1 --infill 5 --out /tmp/wing root.stl tip.stl

Each STL (in mm) is sliced on its own plate. CGs are in the STL's own axes, before --rotate.
"""
import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

APPS = {"bambu": ("BambuStudio", "bambu-studio"), "orca": ("OrcaSlicer", "orca-slicer"),
        "prusa": ("PrusaSlicer", "prusa-slicer")}
KINDS = {"printer": "machine", "process": "process", "filament": "filament"}
# G-code features that are thrown away or are not part of the airframe.
WASTE = re.compile(r"skirt|brim|support|tower|custom|flush|undefined|^$", re.I)


def find_app(slicer, app=None, profiles=None):
    """Return (executable, folder of built-in profiles)."""
    bundle, command = APPS[slicer]
    folders = [Path(app)] if app else [Path("/Applications") / f"{bundle}.app",
                                       Path.home() / "Applications" / f"{bundle}.app"]
    for folder in folders:
        program = folder / "Contents/MacOS" / bundle
        if program.is_file():
            return program, Path(profiles or folder / "Contents/Resources/profiles")
    program = app if app and Path(app).is_file() else shutil.which(app or command)
    if not program:
        raise SystemExit(f"{bundle} not found; install it, or give its path with --app")
    here = Path(program).resolve().parent
    guesses = [here.parent / "resources/profiles", here / "resources/profiles",  # the second in an unpacked AppImage
               Path(f"/usr/share/{bundle}/profiles"), Path(f"/usr/share/{bundle}/resources/profiles")]
    found = profiles or next((g for g in guesses if g.is_dir()), None)
    if not found:
        raise SystemExit(f"cannot find {bundle}'s built-in profiles; give their folder with --profiles")
    return Path(program), Path(found)


# --- geometry ---------------------------------------------------------------------------------------

def read_stl(path):
    data = Path(path).read_bytes()
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        return [tuple(v[i:i + 3] for i in (3, 6, 9)) for v in struct.iter_unpack("<12fH", data[84:])]
    points = [tuple(map(float, m.split()[1:4]))
              for m in re.findall(r"vertex\s+\S+\s+\S+\s+\S+", data.decode("ascii", "replace"))]
    if not points or len(points) % 3:
        raise SystemExit(f"{path} is not a readable STL file")
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]


def write_stl(path, triangles):
    with open(path, "wb") as file:
        file.write(bytes(80) + struct.pack("<I", len(triangles)))
        for a, b, c in triangles:
            file.write(struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0))


def rotation(degrees):
    """Matrix that rotates about X, then Y, then Z."""
    (sx, cx), (sy, cy), (sz, cz) = ((math.sin(math.radians(d)), math.cos(math.radians(d))) for d in degrees)
    return ((cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx),
            (sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx),
            (-sy, cy * sx, cy * cx))


def apply(matrix, point):
    return tuple(sum(row[i] * point[i] for i in range(3)) for row in matrix)


def transpose(matrix):
    return tuple(zip(*matrix))


def bounds(points):
    columns = list(zip(*points))
    return [min(c) for c in columns], [max(c) for c in columns]


def mesh_facts(triangles):
    volume, edges = 0.0, {}
    for a, b, c in triangles:
        volume += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                   + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
        keys = [tuple(round(x, 4) for x in p) for p in (a, b, c)]
        for start, end in zip(keys, keys[1:] + keys[:1]):
            if start < end:
                edges[start, end] = edges.get((start, end), 0) + 1
            elif end < start:
                edges[end, start] = edges.get((end, start), 0) - 1
    return volume, sum(1 for count in edges.values() if count)


def resting(triangles, floor):
    """Area in mm2 on the bed, and area above it that faces down by more than 45 degrees."""
    contact = overhang = 0.0
    for a, b, c in triangles:
        u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
        normal = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        size = math.hypot(*normal)
        if size and normal[2] / size < -0.7072:
            if max(a[2], b[2], c[2]) - floor < 0.05:
                contact += size / 2
            else:
                overhang += size / 2
    return contact, overhang


# --- profiles ---------------------------------------------------------------------------------------

def json_profiles(folder, kind):
    """{name: file} of Bambu Studio's JSON profiles of one kind, from every vendor."""
    files = sorted(folder.glob(f"*/{KINDS[kind]}/**/*.json"))
    return {json.loads(file.read_text()).get("name", file.stem): file for file in files}


def merged(index, name, kind):
    """A Bambu profile with its parents merged in, which the command line does not do itself."""
    if name not in index:
        raise SystemExit(f"no {kind} profile named '{name}'; use --list {kind}")
    own, result = json.loads(index[name].read_text()), {}
    if own.get("inherits"):
        result.update(merged(index, own["inherits"], kind))
    includes = own.get("include") or []
    for part in [includes] if isinstance(includes, str) else includes:
        extra = merged(index, part, kind)
        result.update({k: v for k, v in extra.items() if k not in ("name", "type", "from", "instantiation")})
    result.update(own)
    result.pop("include", None)
    return result


def opc_strings(path):
    """Length-prefixed text in one of OrcaSlicer's binary profile packages."""
    data = path.read_bytes()
    for match in re.finditer(rb"[\x01-\xff]\x00{7}(?=[ -~])", data):
        size = data[match.start()]
        text = data[match.end():match.end() + size]
        if len(text) == size and all(32 <= byte < 127 for byte in text):
            yield text.decode()


def prusa_data(folder, profiles):
    """A private PrusaSlicer data folder with every built-in printer enabled."""
    (folder / "vendor").mkdir(parents=True)
    lines = []
    for file in sorted(profiles.glob("*.ini")):
        text = file.read_text(errors="replace")
        if "technology = SLA" in text and "technology = FFF" not in text:
            continue
        shutil.copy(file, folder / "vendor")
        lines.append(f"[vendor:{file.stem}]")
        for model, body in re.findall(r"^\[printer_model:([^\]]+)\]\n(.*?)(?=^\[|\Z)", text, re.M | re.S):
            variants = re.search(r"^variants\s*=\s*(.+)$", body, re.M)
            if variants:
                lines.append(f"model:{model} = " + ";".join(v.strip() for v in variants[1].split(";") if v.strip()))
    (folder / "PrusaSlicer.ini").write_text("\n".join(lines) + "\n")


def list_profiles(slicer, program, profiles, kind, printer):
    if slicer == "bambu":
        index, names = json_profiles(profiles, kind), []
        for name, file in index.items():
            if json.loads(file.read_text()).get("instantiation") != "true":
                continue
            fits = merged(index, name, kind).get("compatible_printers") if printer else None
            if not fits or printer in fits:
                names.append(name)
        return names
    if slicer == "orca":
        shape = {"printer": r".* nozzle$", "process": r"\d*\.\d+ ?mm .*@", "filament": r"(?!\d*\.\d+ ?mm ).+ @"}[kind]
        names = set()
        for package in profiles.glob("*.opc"):
            texts = set(opc_strings(package))
            if printer and printer not in texts and package.stem != "OrcaFilamentLibrary":
                continue
            names |= {t for t in texts if re.match(shape, t) and "@base" not in t and not t.endswith(".json")}
        return sorted(names)
    with tempfile.TemporaryDirectory() as temp:
        data, reply = Path(temp) / "data", Path(temp) / "reply.json"
        prusa_data(data, profiles)
        command = [program, "--datadir", data, "--output", reply]
        if kind != "printer" and not printer:
            raise SystemExit("give --printer to list PrusaSlicer's process and filament profiles")
        command += ["--query-printer-models"] if kind == "printer" else \
            ["--printer-profile", printer, "--query-print-filament-profiles"]
        done = subprocess.run(list(map(str, command)), capture_output=True, text=True, timeout=120)
        if not reply.exists():
            raise SystemExit("PrusaSlicer could not list profiles:\n" + (done.stdout + done.stderr)[-800:])
        answer = json.loads(reply.read_text())
    if kind == "printer":
        return sorted({p["name"] for m in answer["printer_models"] for v in m["variants"]
                       for p in v["printer_profiles"]})
    if kind == "process":
        return [p["name"] for p in answer["print_profiles"]]
    return sorted({f for p in answer["print_profiles"] for f in p["filament_profiles"]})


# --- slicing ----------------------------------------------------------------------------------------

def shortcuts(slicer, walls, infill, vase):
    """Process settings for the options that have a different name in each slicer."""
    prusa = slicer == "prusa"
    names = {"walls": "perimeters", "infill": "fill_density", "top": "top_solid_layers", "vase": "spiral_vase",
             "support": "support_material"} if prusa else \
            {"walls": "wall_loops", "infill": "sparse_infill_density", "top": "top_shell_layers",
             "vase": "spiral_mode", "support": "enable_support"}
    settings = {}
    if vase:
        settings = {names["vase"]: "1", names["walls"]: "1", names["infill"]: "0%", names["top"]: "0",
                    names["support"]: "0"}
    if walls is not None:
        settings[names["walls"]] = str(walls)
    if infill is not None:
        settings[names["infill"]] = f"{infill:g}%"
        if infill == 100:  # the usual sparse patterns are refused at 100%
            settings["fill_pattern" if prusa else "sparse_infill_pattern"] = "zig-zag" if slicer == "bambu" else "rectilinear"
    return settings


def override(profile, settings):
    for key, value in settings.items():
        old = profile.get(key)
        profile[key] = [value] * max(1, len(old)) if isinstance(old, list) else value


def command_for(slicer, program, profiles, work, out, stl, printer, process, filament, settings, filament_settings):
    """Write the profiles the slicer needs into `work` and return its command line."""
    data = work / "data"
    if slicer == "prusa":
        prusa_data(data, profiles)
        lines = {**settings, **filament_settings, "binary_gcode": "0"}
        (work / "changes.ini").write_text("".join(f"{k} = {v}\n" for k, v in lines.items()))
        return [program, "--datadir", data, "--printer-profile", printer, "--print-profile", process,
                "--material-profile", filament, "--load", work / "changes.ini", "--dont-arrange",
                "--export-gcode", "--output", out / f"{stl.stem}.gcode", stl]
    files = {}
    names = {"printer": printer, "process": process, "filament": filament}
    changes = {"printer": {}, "process": settings, "filament": filament_settings}
    if slicer == "bambu":
        data.mkdir()
        for kind, name in names.items():
            profile = merged(json_profiles(profiles, kind), name, kind)
            fits = profile.get("compatible_printers")
            if kind != "printer" and fits and printer not in fits:
                raise SystemExit(f"{kind} profile '{name}' is not made for '{printer}'; use --printer with --list {kind}")
            override(profile, changes[kind])
            files[kind] = work / f"{kind}.json"
            files[kind].write_text(json.dumps(profile))
    else:
        # OrcaSlicer merges parents itself, but only for presets stored in its data folder.
        (data / "system").mkdir(parents=True)
        label = struct.pack("<Q", len(printer)) + printer.encode()
        packages = [p for p in profiles.glob("*.opc") if label in p.read_bytes()]
        if not packages:
            raise SystemExit(f"no OrcaSlicer package has a printer named '{printer}'; use --list printer "
                             "(OrcaSlicer 2.5 or later is needed)")
        for package in {*packages, profiles / "OrcaFilamentLibrary.opc"}:
            shutil.copy(package, data / "system")
        ids = {"printer": "printer_settings_id", "process": "print_settings_id", "filament": "filament_settings_id"}
        for kind, name in names.items():
            folder = data / "user/default" / KINDS[kind]
            folder.mkdir(parents=True)
            own = f"airframe {kind}"
            values = {k: [v] for k, v in changes[kind].items()} if kind == "filament" else changes[kind]
            files[kind] = folder / f"{own}.json"
            files[kind].write_text(json.dumps({
                "type": KINDS[kind], "name": own, "from": "User", "inherits": name, "version": "2.5.0.0",
                ids[kind]: [own] if kind == "filament" else own, **values}))
    return [program, "--datadir", data, "--debug", "2", "--load-settings", f"{files['printer']};{files['process']}",
            "--load-filaments", files["filament"], "--outputdir", out, "--orient", "0", "--slice", "0",
            "--export-3mf", f"{stl.stem}.3mf", stl]


def placement(project):
    """Rotation and XY shift the slicer gave the part, from the 3MF it wrote."""
    with zipfile.ZipFile(project) as archive:
        model = archive.read("3D/3dmodel.model").decode()
    numbers = re.search(r'<item\b[^>]*\btransform="([^"]+)"', model)
    if not numbers:
        raise SystemExit(f"{project} does not say where the part was placed")
    v = list(map(float, numbers[1].split()))
    return transpose((v[0:3], v[3:6], v[6:9])), v[9:11]  # 3MF uses row vectors


def read_gcode(text):
    """Filament length, its first moment and the extents, for each printed feature."""
    position, extruder, absolute, relative_e, feature = [0.0, 0.0, 0.0], 0.0, True, False, ""
    features, points = {}, []
    for line in text.splitlines():
        if line.startswith(";"):
            found = re.match(r";\s?(?:TYPE|FEATURE):\s*(.*)", line)
            feature = found[1].strip() if found else feature
            continue
        words = line.split(";")[0].split()
        if not words:
            continue
        code = words[0]
        if code in ("G90", "G91"):
            absolute = code == "G90"
        elif code in ("M82", "M83"):
            relative_e = code == "M83"
        elif code in ("G92", "G0", "G1", "G2", "G3"):
            args = {}
            for word in words[1:]:
                try:
                    args[word[0]] = float(word[1:])
                except ValueError:
                    pass
            if code == "G92":
                extruder = args.get("E", extruder)
                continue
            start = position
            position = [args[axis] + (0 if absolute else start[i]) if axis in args else start[i]
                        for i, axis in enumerate("XYZ")]
            length = 0.0
            if "E" in args:
                length = args["E"] if relative_e else args["E"] - extruder
                extruder = extruder + length
            # Extrusion without XY motion only undoes a retraction; negative extrusion is a wipe.
            if length <= 0 or not ("X" in args or "Y" in args or "I" in args or "J" in args):
                continue
            middle = [(a + b) / 2 for a, b in zip(start, position)]
            if code in ("G2", "G3"):
                center = start[0] + args.get("I", 0), start[1] + args.get("J", 0)
                first = math.atan2(start[1] - center[1], start[0] - center[0])
                last = math.atan2(position[1] - center[1], position[0] - center[0])
                turn = (last - first if code == "G3" else first - last) % (2 * math.pi) or 2 * math.pi
                radius = math.hypot(start[0] - center[0], start[1] - center[1]) * math.sin(turn / 2) / (turn / 2)
                angle = first + turn / 2 * (1 if code == "G3" else -1)
                middle[:2] = center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)
            total = features.setdefault(feature, [0.0, 0.0, 0.0, 0.0])
            total[0] += length
            for i in range(3):
                total[i + 1] += length * middle[i]
            if not WASTE.search(feature):
                points += [start, position]
    return features, points


def gcode_settings(text):
    return dict(re.findall(r"^; (\w+) = (.*)$", text, re.M))


def same(wanted, actual):
    def clean(value):
        value = value.strip().strip('"').rstrip("%")
        try:
            return float(value)
        except ValueError:
            return value
    return clean(wanted) == clean(actual) or all(clean(wanted) == clean(a) for a in re.split("[,;]", actual))


def print_time(text):
    found = re.search(r"total estimated time: (.+)$", text, re.M) or \
        re.search(r"^; estimated printing time \(normal mode\) = (.+)$", text, re.M)
    if not found:
        return None
    return sum(int(n) * {"d": 1440, "h": 60, "m": 1, "s": 1 / 60}[unit]
               for n, unit in re.findall(r"(\d+)([dhms])", found[1]))


def run(stl, slicer, printer, process, filament, out, settings=None, filament_settings=None, rotate=(0, 0, 0),
        app=None, profiles=None, timeout=900):
    """Slice one STL. Returns a dict; files go to `out`. Raises SystemExit if there is no usable result."""
    settings, filament_settings = settings or {}, filament_settings or {}
    # Absolute, but with links kept: some launchers go by the name they are started with.
    program, profiles = (path.absolute() for path in find_app(slicer, app, profiles))
    stl, out = Path(stl), Path(out).resolve()
    if not stl.is_file():
        raise SystemExit(f"no such file: {stl}")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new --out")
    warnings = []
    triangles = read_stl(stl)
    volume, open_edges = mesh_facts(triangles)
    if open_edges:
        warnings.append(f"mesh is not closed ({open_edges} unmatched edges): mass and walls may be wrong")
    turn = rotation(rotate)
    turned = [tuple(apply(turn, p) for p in t) for t in triangles]
    low, high = bounds([p for t in turned for p in t])
    size = [b - a for a, b in zip(low, high)]
    if max(size) < 5:
        warnings.append(f"largest dimension is {max(size):.3g} mm: was the STL exported in millimeters?")
    contact, overhang = resting(turned, low[2])
    if contact < 25:
        warnings.append(f"only {contact:.0f} mm2 rests on the bed: turn the part with --rotate or add a brim")
    middle = [(a + b) / 2 for a, b in zip(low, high)]
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        part = work / f"{re.sub(r'[^A-Za-z0-9_-]', '_', stl.stem)}.stl"
        # Centered in XY and resting on Z = 0, so the slicer's placement can be undone exactly.
        write_stl(part, [tuple((p[0] - middle[0], p[1] - middle[1], p[2] - low[2]) for p in t) for t in turned])
        command = command_for(slicer, program, profiles, work, out, part, printer, process, filament,
                              settings, filament_settings)
        if slicer == "prusa":
            center = prusa_center(program, work, printer)
            command[-1:-1] = ["--center", f"{center[0]},{center[1]}"]
        try:
            # Run in the temporary folder, because OrcaSlicer leaves a log file where it is started.
            done = subprocess.run(list(map(str, command)), capture_output=True, text=True, timeout=timeout, cwd=work)
        except subprocess.TimeoutExpired:
            raise SystemExit(f"{slicer} did not finish {stl.name} within {timeout} s")
    log = done.stdout + done.stderr
    files = sorted(out.glob("*.gcode"))
    # PrusaSlicer exits with 0 and writes nothing when the part does not fit.
    if done.returncode or len(files) != 1:
        raise SystemExit(f"{slicer} did not slice {stl.name} (exit {done.returncode}). End of its output:\n{log[-1200:]}")
    text = files[0].read_text(errors="replace")
    used = gcode_settings(text)
    for key, value in {**settings, **filament_settings}.items():
        if key not in used:
            raise SystemExit(f"the slicer does not know the setting '{key}'")
        if not same(value, used[key]):
            raise SystemExit(f"setting {key} is {used[key]} in the G-code, not {value}")
    density = float(re.split("[,;]", used.get("filament_density", "0"))[0])
    diameter = float(re.split("[,;]", used.get("filament_diameter", "1.75"))[0])
    if density <= 0:
        raise SystemExit("filament density is 0 in the G-code: the profiles did not load properly")
    if slicer == "prusa":
        placed, shift = rotation((0, 0, 0)), center
    else:
        placed, shift = placement(next(out.glob("*.3mf")))
        # G-code positions are the nozzle's, which some printers offset from the bed's axes.
        offset = re.split("[,;]", used.get("extruder_offset", "0x0"))[0].split("x")
        shift = [s - float(o) for s, o in zip(shift, offset)]
    features, points = read_gcode(text)
    grams = math.pi * diameter ** 2 / 4 * density / 1000
    kept = {name: total for name, total in features.items() if not WASTE.search(name)}
    length = sum(total[0] for total in kept.values())
    if not length:
        raise SystemExit("found no printed features in the G-code")

    def to_mesh(point):
        x, y, z = apply(transpose(placed), (point[0] - shift[0], point[1] - shift[1], point[2]))
        return x + middle[0], y + middle[1], z + low[2]

    cg = apply(transpose(turn), to_mesh([sum(t[i] for t in kept.values()) / length for i in (1, 2, 3)]))
    print_low, print_high = bounds([to_mesh(p) for p in points])
    for i, axis in enumerate("XYZ"):
        for side, gap in (("low", print_low[i] - low[i]), ("high", high[i] - print_high[i])):
            if gap > 1.0:
                warnings.append(f"toolpaths stop {gap:.1f} mm short of the part's {side} {axis} end (print axes): "
                                "an edge there is too thin to print")
    waste = sum(t[0] for name, t in features.items() if re.search("support", name, re.I)) * grams
    if overhang > 100 and not waste:
        warnings.append(f"{overhang / 100:.0f} cm2 faces down by more than 45 degrees and no support is printed")
    # The slicer's total also counts priming, so it is a little more than the sum over the toolpaths.
    total = re.search(r"^; (?:total )?filament (?:weight|used) \[g\] ?[:=] ?([\d.]+)", text, re.M)
    everything = sum(t[0] for t in features.values()) * grams
    if not total:
        warnings.append("no filament total in the G-code to check the mass against")
    elif abs(float(total[1]) - everything) > max(1.5, 0.02 * everything):
        warnings.append(f"toolpaths add up to {everything:.1f} g but the slicer says {total[1]} g: do not trust the CG")
    return {"part": stl.name, "mass_g": length * grams, "cg_mm": [round(c, 2) for c in cg],
            "support_g": waste, "minutes": print_time(text), "print_size_mm": [round(s, 1) for s in size],
            "solid_volume_cm3": volume / 1000, "density_g_cm3": density,
            "features_g": {name: round(t[0] * grams, 3) for name, t in sorted(kept.items())},
            "files": [str(f) for f in sorted(out.iterdir())], "warnings": warnings}


def prusa_center(program, work, printer):
    reply = work / "models.json"
    subprocess.run(list(map(str, [program, "--datadir", work / "data", "--query-printer-models", "--output", reply])),
                   capture_output=True, timeout=120)
    for model in json.loads(reply.read_text())["printer_models"] if reply.exists() else []:
        for variant in model["variants"]:
            for profile in variant["printer_profiles"]:
                if profile["name"] == printer:
                    bed = profile["bed"]
                    if bed["type"] != "Rectangle":
                        return 0.0, 0.0
                    origin = [float(n) for n in re.findall(r"-?[\d.]+", str(bed["origin"]))]
                    return bed["width"] / 2 - origin[0], bed["height"] / 2 - origin[1]
    raise SystemExit(f"no printer profile named '{printer}'; use --list printer")


def pairs(items):
    settings = {}
    for item in items:
        key, sign, value = item.partition("=")
        if not sign:
            raise SystemExit(f"write settings as KEY=VALUE, not '{item}'")
        settings[key.strip()] = value.strip()
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("items", nargs="*", help="STL files in mm; with --list, text the names must contain")
    parser.add_argument("--slicer", required=True, choices=sorted(APPS))
    parser.add_argument("--list", choices=list(KINDS), help="list the built-in profiles of this kind")
    parser.add_argument("--printer")
    parser.add_argument("--process")
    parser.add_argument("--filament")
    parser.add_argument("--walls", type=int)
    parser.add_argument("--infill", type=float, help="percent")
    parser.add_argument("--vase", action="store_true", help="one continuous wall, no infill, no top")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="process setting")
    parser.add_argument("--set-filament", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--rotate", type=float, nargs=3, default=(0, 0, 0), metavar=("X", "Y", "Z"),
                        help="degrees about X, then Y, then Z, to lay the parts on the bed")
    parser.add_argument("--out", help="new or empty folder; each part gets a subfolder")
    parser.add_argument("--app", help="slicer app or executable")
    parser.add_argument("--profiles", help="folder of the slicer's built-in profiles")
    parser.add_argument("--timeout", type=float, default=900, help="seconds per part")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.list:
        program, profiles = find_app(args.slicer, args.app, args.profiles)
        names = list_profiles(args.slicer, program, profiles, args.list, args.printer)
        words = [word.lower() for word in args.items]
        print("\n".join(n for n in names if all(w in n.lower() for w in words)) or "none match")
        return
    missing = [f"--{n}" for n in ("printer", "process", "filament", "out") if not getattr(args, n)]
    if missing or not args.items:
        parser.error("needs " + ", ".join(missing + ([] if args.items else ["an STL file"])))
    stems = [Path(item).stem for item in args.items]
    if len(set(stems)) != len(stems):
        parser.error("parts need different file names")
    settings = {**shortcuts(args.slicer, args.walls, args.infill, args.vase), **pairs(args.set)}
    parts = [run(item, args.slicer, args.printer, args.process, args.filament, Path(args.out) / stem, settings,
                 pairs(args.set_filament), args.rotate, args.app, args.profiles, args.timeout)
             for item, stem in zip(args.items, stems)]
    total = sum(p["mass_g"] for p in parts)
    cg = [round(sum(p["mass_g"] * p["cg_mm"][i] for p in parts) / total, 2) for i in range(3)]
    if args.json:
        print(json.dumps({"parts": parts, "total_g": total, "cg_mm": cg}, indent=2))
    else:
        print(f"{'part':<24}{'mass g':>8}{'support g':>11}{'time':>8}   CG x, y, z mm (STL axes)")
        for p in parts:
            time = "?" if p["minutes"] is None else f"{int(p['minutes'] // 60)}h{int(p['minutes'] % 60):02d}"
            print(f"{p['part']:<24}{p['mass_g']:8.1f}{p['support_g']:11.1f}{time:>8}   "
                  + ", ".join(f"{c:.1f}" for c in p["cg_mm"]))
        print(f"{'total':<24}{total:8.1f}{'':>19}   " + ", ".join(f"{c:.1f}" for c in cg))
        print(f"files in {os.path.abspath(args.out)}")
    for p in parts:
        for warning in p["warnings"]:
            print(f"warning: {p['part']}: {warning}", file=sys.stderr)


if __name__ == "__main__":
    main()
