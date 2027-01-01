---
name: propulsion
description: Estimate how an electric motor, propeller and battery will fly a small fixed-wing aircraft - static thrust, thrust-to-weight, current draw, motor, speed controller and battery limits, cruise power, flight time, range, top speed and climb rate. Use this skill whenever the user asks which motor, prop, Kv, ESC or battery to use, how long or how far an aircraft will fly, how fast it will go, whether a motor, ESC or battery is over its current limit or has enough power, or wants to make sense of wattmeter or thrust-stand readings, even if they only ask "is a 3S 2200 enough?" or "what prop should I run?". Not for the airframe's drag, stability or CG (use aerosandbox), multirotor hover, ducted fans, combustion engines, or designing a propeller's shape.
---

# Electric power, flight time and top speed

The script matches motor and propeller torque, then thrust and drag. It reports each result as a range. Give the
user the range, not its middle.

## Run

`scripts/power.py` in this skill's folder needs only Python 3.10 or later. Copy `examples/powertrain.json` to start;
its propeller numbers are made up, so replace them.

```bash
P=<this skill's folder>/scripts/power.py
python3 $P powertrain.json          # add --json for machine-readable output
```

- **Motor:** `kv`, `resistance_ohm` and `no_load_a` from the maker, `max_a`, and `count` if there is more than one.
- **Battery:** `cells`, `capacity_ah`, `max_c`. `usable` is the share of capacity to fly on, 0.8 by default. Without
  `resistance_ohm` for the whole pack the script assumes a value and says so. For other than LiPo set `full_cell_v`
  and `average_cell_v` (4.2 and 3.7).
- `other_watts`: receiver, servos, autopilot, camera and video.
- **Drag:** best from the aerosandbox skill. Save `stability.py plane.json --json > stability.json` with speeds from just
  above stall to past the expected top speed, and set `"stability": "stability.json"` in place of `mass_kg` and `drag`.
  Or give `drag` as rows of `[speed m/s, low N, high N]`.
- `extra_drag_area_m2`: `[low, high]` CD × area of what the drag leaves out, such as gear, mounts, gaps and cooling. It
  often matters more than the prop. The su2 skill can estimate parts of it.

Resolve every warning, or tell the user what it means.

## Propeller data

Use measured data for the exact propeller. Diameter and pitch alone are not enough: the same size in another
series behaves differently.

The [UIUC propeller database](https://m-selig.ae.illinois.edu/props/propDB.html) has wind tunnel tests of about 250
small propellers. `scripts/props.py` searches it and downloads what you choose:

```bash
D=<this skill's folder>/scripts/props.py
python3 $D apc electric 10x7                            # list matches; words in any order
python3 $D --get apce_10x7 apce_11x5.5 --out props      # writes props/apce_10x7.json and its data files
```

Then set `"prop": "props/apce_10x7.json"` in the powertrain file, and add the maker's `max_rpm` to the propeller's file.
The site states no license, so cite the database in anything published, and do not commit its files to a public repo.

For data from elsewhere, describe the propeller in the powertrain file or in a JSON file of its own:

```json
{"name": "My prop", "diameter_in": 10, "static": [[3000, 0.095, 0.040]],
 "runs": [{"rpm": 5000, "rows": [[0.2, 0.088, 0.041], [0.6, 0.030, 0.025]]}]}
```

- APC publishes performance files for its propellers too. They are calculated, not measured. Convert them to `static`
  rows `[RPM, CT, CP]` and `runs` of `[J, CT, CP]`, with J = speed / (rev/s × diameter), and say where they came from.
- Static data alone gives static thrust and current, but no flight results.
- Many tests stop near 6500 RPM. Above that the script holds the last value, and warns once more
  than 10% past it. In one comparison, bench
  torque near 10,000 RPM was up to a third higher than that, so current is underestimated there.
- Set `max_rpm` from the propeller maker's limit. Slow-flyer propellers have a much lower one.

## Compare propellers

```bash
python3 $P powertrain.json --compare props/*.json --sort range     # or endurance, speed, climb, thrust
```

Each propeller is run on the same aircraft, motor and battery, and ranked by its pessimistic case.

1. Get a few sizes around the motor maker's suggestion, all from one series first: data from one source compares best.
2. Drop any that are over a limit, or whose climb at low speed is poor. High pitch ranks well on speed and range, and can
   leave too little thrust for launch.
3. Treat gaps under about 10% as ties, or 20% if the data comes from different sources. These are rules of thumb.
   Choose between those on ground clearance, noise and what can be bought.
4. Read the notes. "Extrapolated: cruise" means that the flight time and range go beyond what was measured.
5. Run the choice alone, for its full table and warnings. The comparison keeps the aircraft's mass the same.

## Get a wattmeter reading

This improves the answer more than anything else. Nameplate values are optimistic: in T-Motor's bench tables for five
of its motors, full-throttle RPM was 2-18% below what Kv and resistance predict, and current up to 35% below. So
without a reading the script spans from the nameplate to a derated motor.

1. Fit the propeller, tie the aircraft down, and keep everyone out of the propeller's plane and from in front of it.
2. Run to full throttle for a few seconds on a charged battery.
3. Note volts and amps **under load** at the same moment, and RPM from an optical tachometer set to the blade count,
   or from the speed controller's telemetry with the right pole count.

```json
"reading": {"volts": 14.79, "amps": 29.81, "rpm": 10453}
```

It may be taken with another propeller, but then ignore `reading_torque_over_prop_data` and its warning. In the same
tables, a reading with one propeller predicted RPM with others within 5%, and current within 11%, when the other
propeller's torque was measured too.

## Read the result

- **Static thrust** is not thrust in flight. Coarse propellers may be partly stalled standing still, so low static
  thrust can go with a good top speed. Judge a hand launch by thrust and climb near the launch speed.
- **Current** is checked at full throttle on a fresh battery, standing still and at each speed. Battery C ratings are
  often inflated; staying under half is sensible. Heating is not calculated, so feel the motor after a short flight.
- **Duty** is the share of battery voltage the motor needs, not the throttle stick. Cruise near 0.5-0.7 is usual. Near 1
  there is nothing left for climbs or a low battery. Below about 0.4 the speed controller loses more than the script assumes.
- **Endurance** is steady flight in still air on `usable` capacity. Takeoff, climbs, turns and wind shorten it. Do not
  plan a flight to the low end without a reserve.
- **Best endurance speed** at the slowest drag point means the real one may be slower, and near stall. Do not
  recommend flying there; add margin above stall.
- **Top speed** is level flight on an average battery, and the drag must cover it. It says nothing about whether the
  airframe survives: check airframe-structure.
- Trust differences between propellers or batteries more than absolute values. A bigger battery changes the mass, so
  rerun the drag.

## How far to trust it

From a one-off comparison of T-Motor's tables with UIUC data for the APC 11x5.5, which this repo does not include:

- **Without a reading**, the range held the measured power at 46 of the 51 part-throttle points that both cases could
  reach. The motor ranges were fitted to those same tables; only the propeller data was independent.
- **With a reading** from another propeller, predicted power for a given thrust was 7% low to 31% high. Most of that is the
  two sources disagreeing on the same propeller's thrust, so the narrower range is too narrow: allow 20% for the
  propeller data.
- **In flight** it has not been checked against a real aircraft. All the bench tests were standing still, and motors this
  size (about 100 g) only.

Compare with a flight log as soon as there is one: average current at a known steady speed corrects both the drag and
the propulsion at once.
