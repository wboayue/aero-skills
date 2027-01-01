---
name: su2
description: Run SU2 computational fluid dynamics (CFD) on 2D sections, chiefly drag of blunt or closely spaced parts that XFOIL cannot handle - round tubes, tube pairs, fairings, struts, gaps, airfoils with separated flow. Use this skill whenever the user mentions SU2, CFD, RANS, Navier-Stokes, meshing, vortex shedding, or asks how much a fairing would save, what a strut, mast, landing gear leg or wire really costs in drag, or whether an assumed drag coefficient is right, even if they only ask "is it worth fairing the struts?". Also use it to install or repair SU2, or before attempting 3D CFD. Not for attached-flow airfoil polars or hinge moments (use xfoil), nor stability, trim or total aircraft drag (use aerosandbox).
---

# SU2 section CFD

Use SU2 when the cheaper tools cannot answer. A section takes about half a minute if the flow is
steady and several minutes if it sheds vortices; XFOIL takes under a second. A good use is
the drag of exposed parts that would otherwise get a guessed drag coefficient.

## Run a section

The bundled runner, `scripts/section.py` in this skill's folder, meshes with Gmsh, runs SU2 on several
cores and checks that drag has settled. It needs `uv`.

```bash
P=<this skill's folder>/scripts/section.py
uv run $P naca0028:0.060 --speed 45 --out CASE             # fairing, 60 mm chord
uv run $P circle:0.010 --speed 45 --unsteady --out CASE    # one 10 mm tube
uv run $P circle:0.010 circle:0.010@0.026 --speed 45 --unsteady --steps 2500 --out CASE  # a tube pair
uv run $P section.dat:0.211 --speed 20 --alpha 4 --out CASE
```

A shape is `NAME:SIZE[@X[,Y]]` in meters, with the flow toward +X. `NAME` is `circle`, a symmetric NACA 00xx section,
or a coordinate file with a chord of 1. Other NACA sections need a file; the xfoil skill shows how to write one. `--speed` is in m/s. `CASE` must be a new folder
outside the project's repo, because each run writes 10 MB or more. Use `--set KEY=VALUE` for any SU2 setting.

Long runs belong in the background. Keep the total of `--ranks` across simultaneous runs within the
machine's performance cores; more only slows them all.

If `SU2_CFD` is missing, run `scripts/install_su2.sh` from this skill. It downloads and
builds SU2 with MPI, which takes a few minutes on a recent laptop. Tell the user what it will do and get
their agreement first. It is tested on Ubuntu and on Apple Silicon Macs, where the official
downloads are Intel-only.

## Read the output

- `CD` and `CL` use the **first** shape's size. For comparing different shapes use
  `drag_area_mm2_per_mm` (drag / dynamic pressure, per mm of span): multiply it by the exposed length
  to get CD × area for a drag estimate. A fairing's CD on chord is not comparable with a tube's on diameter.
- `settled: false` means do not use the number. Run longer.
- `drift` compares the two halves of the averaging window. It can miss a flow that has not changed
  state yet, so also plot or bin `CD` over time in `history.csv`.
- `drag_share` splits drag by body. A trailing tube can have almost none, or even thrust.

## Choose steady or unsteady

- **Attached flow** (airfoils, fairings near 0 degrees): steady, the default.
- **Blunt shapes** (tubes, stalled airfoils): `--unsteady`. A steady run suppresses the vortex
  shedding that causes most of the drag, or never settles.
- **Mixed sizes:** the time step follows the smallest tube, so a larger one needs `--steps` raised by the size ratio.
- **Tube pairs:** start with 2,500 steps. The flow can sit in a low-drag state for hundreds of steps
  and then switch to a high-drag one.

## How far to trust it

Checked with SU2 8.6.0 at 44.7 m/s:

| Case | SU2 | Reference |
|---|---|---|
| NACA 0012, 0.211 m chord, 2 degrees | CD 0.0122, CL 0.214 | XFOIL with forced transition: 0.0122, 0.223 |
| Same, twice the cells | CD 0.0121, CL 0.214 | |
| One 10 mm tube | CD 1.30-1.34, Strouhal 0.22-0.23 | Experiments: about 1.1-1.2 and 0.2 |

- **The boundary layer is turbulent everywhere.** Results match a rough or tripped surface, so clean
  airfoils look worse than they are. Do not use this setup to compare laminar airfoils.
- **Reynolds number range:** checked with one tube at 31,000 and airfoils from 185,000 to 650,000. The script warns
  outside about 10,000-100,000 for tubes and below 100,000 for other shapes. Small fairings at model speeds are often
  below that: the real flow can stay laminar and separate, so the fairing may save less than computed. Near 200,000 to
  500,000 a real tube's drag drops sharply, which this setup misses. Call such results low confidence.
- **2D overstates shedding drag** by roughly 10-20%, because real vortices break up along the span.
- Differences between shapes are more reliable than absolute values.
- Repeat any result that drives a decision with `--refine 1.5`. It should move by a few percent at most.
- Nothing here includes junctions, part ends, prop wash or sweep.

## If a run fails

- **Diverges in the first iterations:** lower the CFL number, for example `--set CFL_NUMBER=2`, or
  use `--model SA`. Keep `GREEN_GAUSS` gradients: least squares diverges on this mesh.
- **Never settles in steady mode:** the flow is probably shedding. Use `--unsteady`.
- **Setting rejected:** names change between releases. Check `config_template.cfg` in the SU2
  repository at the installed version (8.6.0), not older tutorials.
- `log.txt` holds the full SU2 output. Open `flow.vtu` in ParaView to see the flow.

## Before attempting 3D

The bundled runner is 2D only. A 3D case needs one watertight outer skin, without the internal parts, gaps
and screw holes of a manufacturing CAD model. Expect millions of cells and hours per case. Try a section or
a single part before the whole aircraft, and agree the cost with the user.
