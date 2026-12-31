# aero-skills

Agent skills for low-speed aircraft aerodynamics, aimed at model aircraft, drones and other small designs.

| Skill | Answers | Tool |
| --- | --- | --- |
| [aerosandbox](skills/aerosandbox/SKILL.md) | Is it stable? Where should the CG be? How much trim does it need? | [AeroSandbox](https://github.com/peterdsharpe/AeroSandbox) |
| [xfoil](skills/xfoil/SKILL.md) | Which airfoil? What are its drag, stall and hinge moments? | [XFOIL](https://web.mit.edu/drela/Public/web/xfoil/) |
| [su2](skills/su2/SKILL.md) | How much drag do tubes, struts and fairings have? | [SU2](https://su2code.github.io/) |

Each skill has a script that runs the tool and flags results that did not converge or settle, plus notes on
choosing conditions and judging the answer.

## Install

For Claude Code:

```
/plugin marketplace add wboayue/aero-skills
/plugin install aero-skills@aero-skills
```

Or copy a folder from `skills/` into `.claude/skills/` in your project, or `~/.claude/skills/` for all projects.

## Requirements

- [uv](https://docs.astral.sh/uv/) for the AeroSandbox and SU2 scripts. It installs their Python packages.
- Python 3.10 or later for the XFOIL script.
- XFOIL and SU2, if you use those skills. `install_xfoil.sh` and `install_su2.sh` build them from the official
  source and install to `~/.local`. A [monthly check](.github/workflows/installers.yml) runs both on clean
  Apple Silicon macOS and x86-64 Ubuntu machines and compares a result with a known value. They need:
  - **macOS:** the Xcode command line tools and `brew install gcc libx11 open-mpi pkgconf`.
  - **Ubuntu:** `sudo apt-get install gfortran gcc g++ make libx11-dev libopenmpi-dev openmpi-bin pkg-config
    libglu1-mesa libxrender1 libxcursor1 libxft2 libxinerama1`.

## Try it

```bash
uv run skills/aerosandbox/scripts/stability.py skills/aerosandbox/examples/flying_wing.json
python3 skills/xfoil/scripts/polar.py naca0012 --re 500000 --alpha 0 12 1
uv run skills/su2/scripts/section.py naca0028:0.060 --speed 45 --out /tmp/fairing
```

## Limits

These are estimates for early design. They do not cover structure, flutter, control in gusts or anything else
that decides whether an aircraft is safe to fly. Check important results against test data.

## License

MIT, for the files in this repo. XFOIL, SU2, AeroSandbox and Gmsh have their own licenses and are not included.
