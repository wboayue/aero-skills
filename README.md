<img src="assets/icon.svg" alt="" width="96">

# aircraft-skills

Agent skills for designing model aircraft, drones and other small, low-speed aircraft, from aerodynamics to 3D printing.

| Skill | Answers | Tool |
| --- | --- | --- |
| [aerosandbox](skills/aerosandbox/SKILL.md) | Is it stable? Where should the CG be? How much trim does it need? | [AeroSandbox](https://github.com/peterdsharpe/AeroSandbox) |
| [xfoil](skills/xfoil/SKILL.md) | Which airfoil? What are its drag, stall and hinge moments? | [XFOIL](https://web.mit.edu/drela/Public/web/xfoil/) |
| [su2](skills/su2/SKILL.md) | How much drag do tubes, struts and fairings have, as 2D sections? | [SU2](https://su2code.github.io/) |
| [cad-aero](skills/cad-aero/SKILL.md) | Does the CAD model match the aircraft that was analyzed? Where does it balance? | Any CAD program that exports STL |
| [airframe-structure](skills/airframe-structure/SKILL.md) | Is the spar strong enough? How many g can the wing take? | Beam estimates, no extra program |
| [propulsion](skills/propulsion/SKILL.md) | How long and how fast will it fly? Which motor, prop and battery? | Motor and prop model, with data from the [UIUC propeller database](https://m-selig.ae.illinois.edu/props/propDB.html) |
| [print-airframe](skills/print-airframe/SKILL.md) | What will a printed part weigh, where is its CG, and does it fit? | [Bambu Studio](https://github.com/bambulab/BambuStudio), [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) or [PrusaSlicer](https://github.com/prusa3d/PrusaSlicer) |

Each skill has a script that runs the tool and flags results that did not converge or settle, plus notes on
choosing conditions and judging the answer.

Give Claude dimensions, an airfoil coordinate file for XFOIL and SU2, or STL files for cad-aero and
print-airframe. The skills do not read STEP or other CAD files.

## Install

For Claude Code:

```
/plugin marketplace add wboayue/aircraft-skills
/plugin install aircraft-skills@aircraft-skills
```

Or copy a folder from `skills/` into `.claude/skills/` in your project, or `~/.claude/skills/` for all projects.

Then ask a question, such as:

- Where should I balance a 1 m flying wing with a 25 cm root chord, 15 cm tip chord and tips swept back 10 cm?
- Is Clark Y or NACA 2412 better for a slow trainer at Re 200,000?
- Which 10-14% thick airfoil has the least drag for my flying wing?
- Is it worth fairing an 8 mm round strut at 25 m/s?
- Is an 8 mm carbon tube enough for this wing at 30 m/s?
- Is this CAD model stable, and where should the battery go?
- How long will this fly on a 3S 4000 mAh battery, and how fast?
- Which 9 to 11 inch APC prop gives this wing the most range?
- What will this wing panel weigh if I print it in PLA on a Bambu P1S?

## Requirements

The aerosandbox skill needs only [uv](https://docs.astral.sh/uv/), which installs its Python packages. The cad-aero,
airframe-structure and propulsion skills need only Python 3.10 or later. The print-airframe skill needs Python 3.10 or later and one of the slicers,
installed as usual; it is tested on macOS with Bambu Studio 2.9, OrcaSlicer 2.5 and PrusaSlicer 2.9, and on Ubuntu with OrcaSlicer 2.5. The other
two need their solver, built from the official source:

| Skill | Also needs | Build tools on macOS | Build tools on Ubuntu |
| --- | --- | --- | --- |
| xfoil | Python 3.10 or later, XFOIL; uv to compare airfoils | `gcc libx11` | `gfortran gcc make libx11-dev` |
| su2 | uv, SU2 | `open-mpi pkgconf` | `g++ libopenmpi-dev openmpi-bin pkg-config libglu1-mesa libxrender1 libxcursor1 libxft2 libxinerama1` |

Install the build tools with `brew install` or `sudo apt-get install`. macOS also needs the Xcode command line
tools. Then ask Claude to install XFOIL or SU2, or run the installers yourself:

```bash
git clone https://github.com/wboayue/aircraft-skills.git
cd aircraft-skills
skills/xfoil/scripts/install_xfoil.sh
skills/su2/scripts/install_su2.sh        # takes several minutes
```

Both put their programs in `~/.local/bin`, which must be on your `PATH`:

```bash
export PATH="$HOME/.local/bin:$PATH"     # add this line to your shell's startup file
```

Monthly checks run the [XFOIL](.github/workflows/xfoil.yml) and [SU2](.github/workflows/su2.yml) installers on clean
Apple Silicon macOS and x86-64 Ubuntu machines, and check that each solver gives the same result as an earlier run,
within a small tolerance. Another monthly check slices test parts with OrcaSlicer on
[Ubuntu](.github/workflows/print.yml).

## Run the scripts directly

From a clone of this repo:

```bash
uv run skills/aerosandbox/scripts/stability.py skills/aerosandbox/examples/flying_wing.json
python3 skills/xfoil/scripts/polar.py naca0012 --re 500000 --alpha 0 12 1
uv run skills/xfoil/scripts/screen.py naca0012 naca2412 clarky --re 200000 --cl 0.4
python3 skills/propulsion/scripts/power.py skills/propulsion/examples/powertrain.json
uv run skills/su2/scripts/section.py naca0028:0.060 --speed 45 --out /tmp/fairing   # a new or empty folder
```

## Limits

These are estimates for early design. Strength is a simple beam estimate for the wing only. Flight time and top speed
are ranges, not yet checked against a real flight. Flutter, control in gusts and much else that decides whether an
aircraft is safe to fly are not calculated. Check important results against test data, and load-test a wing before
flying it.

## License

MIT, for the files in this repo. XFOIL, SU2, AeroSandbox, Gmsh and the slicers have their own licenses and are not included.
