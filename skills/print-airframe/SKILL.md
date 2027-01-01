---
name: print-airframe
description: Take airframe parts from CAD to a 3D printer - lay out and split parts, slice STL files with Bambu Studio, OrcaSlicer or PrusaSlicer, and get the real printed mass, center of gravity and print time for stability analysis. Use this skill whenever the user wants to print a wing, fuselage, tail, pod, nose or other aircraft part, asks what a printed part will weigh, whether it fits the printer, how to orient or split it, which walls, infill, vase mode or foaming (LW-PLA, PLA Aero) settings to use, or mentions slicing for an aircraft, even if they only ask "how heavy will this wing be?". Not for CAD modeling itself (use the CAD tool's own skill), stability and CG limits (use aerosandbox), or strength (use airframe-structure).
---

# Printing airframe parts

CAD mass assumes solid material. A printed wing is mostly air, so take mass and CG from the slicer's toolpaths.

## Slice

`scripts/slice.py` in this skill's folder runs the slicer without its window, in a private settings folder. It never
sends anything to a printer. It needs Python 3.10 or later and one of Bambu Studio, OrcaSlicer 2.5 or later, or
PrusaSlicer.

Ask which printer, nozzle and filament the user has. Then get exact profile names:

```bash
P=<this skill's folder>/scripts/slice.py
python3 $P --slicer bambu --list printer P1S
python3 $P --slicer bambu --printer "Bambu Lab P1S 0.4 nozzle" --list filament PLA
```

`--slicer` is `bambu`, `orca` or `prusa`, and `--list` takes `printer`, `process` or `filament`. OrcaSlicer's list is
read out of a binary file and may include names that do not suit the printer; slicing rejects unknown ones.

```bash
python3 $P --slicer bambu --printer "Bambu Lab P1S 0.4 nozzle" --process "0.20mm Standard @BBL X1C" \
    --filament "Bambu PLA Basic @BBL P1S 0.4 nozzle" --walls 1 --infill 3 --rotate 90 0 0 \
    --out /tmp/wing1 root.stl tip.stl
```

- Every STL gets its own plate and the same settings. Use separate runs for parts that need different ones.
- `--set KEY=VALUE` changes any process setting and `--set-filament` any filament setting, by the slicer's own
  names. The script stops if the slicer ignored one.
- Supports: `--set enable_support=1`, or in PrusaSlicer both `--set support_material=1` and
  `--set support_material_auto=1`, because its profiles may support only painted areas.
- The user's own saved presets are not read. Repeat their changes with `--set` and `--set-filament`.
- Add `--json` for mass by feature, file paths and warnings.
- On Linux only OrcaSlicer's AppImage is tested, on Ubuntu 24.04. Unpack it with `--appimage-extract` and give
  `--app squashfs-root/AppRun`. If it reports a missing library, install `libgl1 libegl1 libglu1-mesa libsm6
  libwebkit2gtk-4.1-0 libgtk-3-0t64 libgstreamer-plugins-base1.0-0`. Other installs may also need `--profiles`.

Bambu Studio and OrcaSlicer write a sliced `.3mf` and G-code; PrusaSlicer writes G-code. Have the user open the
result in the slicer and look through the layers before printing.

## Export from CAD

- Export STL in **millimeters**, one closed body per file, in the aircraft's axes. Do not let the CAD program lay
  parts on the bed: use `--rotate`, and the reported CG stays in aircraft axes.
- Use a fine mesh. A chord error of about 0.02 mm keeps facets out of the airfoil.
- In SolidCraft, use `file.export_stl` with `bodies`, `chord: 0.02` and `lay_on_print_faces: false`.

## Choose the layout

- **Orientation:** stand wing panels on a rib end, span up (`--rotate 90 0 0` if span is y). Each layer is then an
  airfoil section, with no supports on the surface. The cost is that bending loads pull the layers apart,
  where a print is weakest, so the spar must carry the bending.
- **Splitting:** keep panels below the printer's height, less a margin. Put joints at ribs, away from the highest
  bending near the root and away from control-surface hinges. Give the joint an alignment pin as well as the spar.
- **Spar and pin holes:** printed holes come out small. Start 0.2 to 0.3 mm over the tube's diameter and print a
  short test ring before the whole panel.
- **Trailing edge:** the script warns when toolpaths stop short of the part. Below about one line width (0.4 to
  0.45 mm) nothing prints and the chord shrinks. Thicken the edge in CAD, then rerun the airfoil with the blunt edge.
- **Vase mode** (`--vase`) suits a closed skin with no holes or internal parts. Model spar tubes and ribs as thin
  slots connected to the outside, or use `--walls 1` with low infill instead.

## Foaming filament

Foaming filaments (LW-PLA, Bambu PLA Aero and ASA-Aero) expand in the nozzle, so they use less flow.

- Mass is filament used × its **unfoamed** density, so lower flow is what makes the part lighter. Do not also
  lower the density.
- Start from a profile for that filament if there is one. Otherwise set density, temperature and flow:
  `filament_density`, `nozzle_temperature` and `filament_flow_ratio` in Bambu Studio and OrcaSlicer;
  `filament_density`, `temperature` and `extrusion_multiplier` in PrusaSlicer.
- Flow depends on temperature and the spool. Get it from a printed single-wall cube, not from this page.

## Judge the result

- **Warnings:** resolve each one, or tell the user why it is acceptable.
- **Mass:** it leaves out supports, skirts and brims, and glue, tape, paint and hardware. Weigh the first part and
  scale the rest by the ratio. Without that, allow several percent either way.
- **Strength:** nothing here checks it. Use the airframe-structure skill, especially for one-wall wings, joints and motor mounts.
- **Temperature:** PLA softens at about 55 to 60 °C, which a dark part in the sun or a closed car can reach.

## Feed it back to stability

The script's CG covers only the parts as modeled. Before the first flight:

1. Double the mass of mirrored parts, and set their combined y to zero.
2. Add the battery, motor, servos, spar, receiver and wiring, each with its mass and x position.
3. Total mass = Σm, and CG x = Σ(m·x) / Σm. Convert to kg and meters, and to the x origin used in the
   aerosandbox input.
4. Rerun the aerosandbox skill with that `mass_kg` and `cg_x_m`. If the CG is outside its limits, move the
   battery first. Ballast is the last resort.
