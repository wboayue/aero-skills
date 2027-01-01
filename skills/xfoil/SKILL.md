---
name: xfoil
description: Run XFOIL on 2D airfoil sections - screening and ranking many airfoils, lift, drag and moment polars, section stall, transition, pressure distribution, flap or elevon section effects and hinge moments for servo sizing. Use this skill whenever the user mentions XFOIL, airfoil polars, Reynolds number effects, Ncrit, transition or laminar flow, asks which airfoil an aircraft or wing should use or whether a thinner or reflexed section would be faster, or needs control-surface hinge torque, even if they only ask "is NACA 0012 the right airfoil?". Also use it to install or repair XFOIL. Not for whole-aircraft stability, trim, CG or total drag (use aerosandbox), nor for round or blunt shapes and CFD (use su2), nor stress.
---

# XFOIL section analysis

XFOIL solves one 2D section. It knows nothing about span, sweep, fuselage, struts or props.

## Run a polar

Use the bundled runner, `scripts/polar.py` in this skill's folder. It turns graphics off, works in a temporary folder
and names the angles that failed, which XFOIL itself leaves out of the polar without a warning.

```bash
P=<this skill's folder>/scripts/polar.py
python3 $P naca0012 --re 630000 --alpha -4 16 0.5
python3 $P section.dat --re 630000 --ncrit 5          # coordinate file
python3 $P naca0012 --re 630000 --xtr 0.05 0.05       # forced transition
python3 $P naca0012 --re 630000 --flap 0.77 -5 --json # flap 5 degrees up
```

Coordinate files must have a chord of 1. For a named section that is not NACA 4- or 5-digit, such as Clark Y, write
a file from AeroSandbox's copy of the UIUC database:

```bash
uv run --with aerosandbox==4.6.2 python -c "import aerosandbox as asb; asb.Airfoil('clarky').write_dat('clarky.dat')"
```

To compare many cases, import `run()` from `polar.py`. A polar takes about a second, so run
several at once.

If `xfoil` is missing, run `scripts/install_xfoil.sh` from this skill. It downloads and
builds MIT's source, and installs to `~/.local/bin`. It needs `gfortran`, a C compiler and libX11. Tell
the user what it will do and get their agreement first. It is tested on
Apple Silicon macOS and Ubuntu.

## Choose an airfoil

`scripts/screen.py` ranks airfoils by drag at the cruise lift coefficient with NeuralFoil, a fast stand-in for XFOIL,
then runs the best few in XFOIL. It needs `uv`; only `--confirm` needs XFOIL.

```bash
S=<this skill's folder>/scripts/screen.py
uv run $S naca0012 naca2412 clarky mine.dat --re 150000 250000 --cl 0.4 --confirm 4
uv run $S --all --re 150000 250000 --cl 0.4 --thickness 0.10 0.14 --min-cm -0.03 --confirm 5
```

`--all` takes the 2,174 sections in AeroSandbox's copy of the UIUC database, usually in under 30 seconds.

1. **Work out the conditions first:** the cruise CL is weight / (½ × 1.225 × speed² × wing area), and the Reynolds
   numbers are those of the root and tip. Give `--stall-re` at the stall speed.
2. **Set limits that matter to the aircraft,** or the thinnest section wins. Use `--thickness` for the spar and for
   stiffness, `--min-clmax` for landing speed, and `--min-cm` near 0 for a tailless aircraft.
3. **Look down the list, not only at the first row.** Ranking is by the average drag of a clean and a rough surface.
   Sections within about 3% are tied, so choose between them on maximum lift, thickness and how easy they are to
   build. Check the trailing edge in particular: many are too thin to print.
4. **Run `polar.py` on the choice** over the full range of angles, before relying on stall or off-cruise drag.

In a one-off comparison with XFOIL on 151 random sections at Re 60,000 to 400,000, the order was almost the same (rank
correlation 0.99) and drag differed by less than 4% for nine in ten, 9% at worst. NeuralFoil is trained on XFOIL, so
this shows that it copies XFOIL well, not that either is right. Maximum lift was mostly within 5% of XFOIL's, but up
to 18% off for a few sections.

Sections where NeuralFoil is unsure of its cruise drag are rejected and counted, often high-lift ones such as S1223. Run
those with `polar.py`. A `?` marks a maximum lift that it is unsure of, or where it saw no stall. Angles in the `--json`
output are from the chord line, so they differ from `polar.py` if a file stores its section at a tilt.

## Choose the conditions

- **Reynolds number:** speed × chord / 1.46e-5 (sea level, meters). Run
  both the root and tip chords of a tapered wing. Run stall questions at the Reynolds number of the
  stall speed, not of cruise.
- **Ncrit:** 9 for clean air. Use about 5 as a stand-in for prop wash or a rough surface.
- **Surface quality:** also run `--xtr 0.05 0.05`. A hand-built or printed wing will not keep the
  laminar flow of a perfect one, and this can double low-angle drag. Report both as a range. An airfoil
  that wins only in the clean case is a poor choice here.
- **Mach:** below about 0.2 the default of 0 is fine.

## Flaps, control surfaces and hinge moments

In `--flap HINGE DEGREES` the hinge is a chord fraction. Positive is trailing edge down, the same as in
AeroSandbox. The hinge gap is not modeled.

With a flap, the `Chinge` column gives the moment per unit span divided by q × c², where c is the
**full** section chord, not the flap chord. Positive pushes the trailing edge up. For servo torque,
integrate `Chinge × q × c²` along the control surface's span, at the largest deflection for each speed, and add
margin for linkage geometry, friction and gusts.

## Judge the result

- **Missing angles:** try a smaller step, then another panel count (`panels=` in `run()`). Never
  interpolate across a gap near stall.
- **Maximum lift:** it is only found if CL falls again at higher angles that converged. Otherwise
  say "at least", as the script does. XFOIL tends to overpredict it, and a finite wing gets less than its section.
  Ignore results more than a few degrees past stall, even when they converge.
- **Symmetric sections:** CL and CM must be zero at 0 degrees, and mirror between plus and minus.
- **Cross-check:** NeuralFoil in AeroSandbox is trained on XFOIL, so agreement catches setup
  mistakes but is not independent evidence. Wind tunnel data is.
- **Section choice:** compare drag at the cruise CL, not just best lift-to-drag ratio. On a tailless
  aircraft compare CM too: a cambered section with negative CM needs up-elevon to trim.
- **Whole aircraft:** estimate total drag before claiming a speed gain (the aerosandbox skill can help).
  Fuselage, gear and other exposed parts often dominate, so a better section may move top speed little.

## Driving XFOIL directly

Needed for pressure plots (`CPWR file` in OPER) or inverse design. Pipe commands on stdin and always
set a timeout, because an unexpected prompt derails every command after it.

- Start with `PLOP`, `G F`, then a blank line to disable graphics.
- `INIT` is a toggle. Send it only after a solution, to restart from a clean boundary layer. Sent
  first, it does the opposite and nothing converges.
- In GDES, `FLAP` reads the hinge x, `999`, the thickness fraction and the angle on separate lines.
  `EXEC` then makes it the current airfoil; without it the flap is ignored.
- Use short file names in the current directory. `PACC` reopening an existing polar appends to it.
- The Orr-Sommerfeld frequency plots need a database that the installer does not set up. Polars and
  transition do not use it.
