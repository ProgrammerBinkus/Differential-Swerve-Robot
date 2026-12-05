# Motor and steering findings, December 2026

A log of what the December robot sessions found, what was changed, and the evidence for each
conclusion. Newest results are at the bottom of each section. Commands run on the Pi from `~/robot`
with `venv/bin/python -m tools.<name>`; every tool pauses the robot program while it runs.

## Summary

| Symptom | Cause | Fix | Status |
|---|---|---|---|
| FL and FR "dead", most motors "dead" in single-motor tests | Not dead. With one motor driven and its partner braked, a module needs more force than one motor gives through the new pinions. Every motor and board works when both motors of a wheel push together. | Judge motors only with both motors pushing (`tools.power_scan`). | Confirmed 2026-12-04 |
| FL and FR barely steer in normal driving | Power bands (`motor_bands`) sat just below the power the wheels need, and M5 had no forward band. With `steer_limit` 0.4 the robot never reached the moving power. | Bands re-measured with both motors pushing: start = where the wheel starts moving. | Fixed 2026-12-04 |
| BR runs away (error grows instead of shrinking) | BR steered the wrong way: told +, it turned −. | BR `motor_a` M6, `motor_b` M7 (was M7, M6). | Fixed 2026-12-04 |
| Steering random: a wheel turns either way when nudged | Reverse far stronger than forward at the same setting: an unmatched pair rolls the wheel instead of steering it. | Matched bands: forward 0.66-0.72 with reverse 0.22-0.28 (FR 0.66-0.69 / 0.22-0.25). | Fixed 2026-12-05 |
| A wheel stops dead and pushing harder doesn't help | The H-bridge's 4.2 A overcurrent trip: at too high a power, or reversing a still-spinning motor, the chip cuts out and gives no push at all. A tired battery makes it cut out sooner. | Band tops below the trip points; optional `reverse_coast_ms`; swap the battery in time. | Fixed 2026-12-05 |
| Wheels settle far from their target while driving | kP 1.1 / limit 0.4 gave too little steering push against the drive | kP 4, steering limit 1 | Saved 2026-12-05 |
| A stalled motor would be left pushing | No current sensing | Stall guard in the robot code (2 s, then 1 s off) | Added 2026-12-05 |
| FL stuck at one angle, errors repeat exactly run to run | FL's MT6701 locked up and kept reporting one angle (registers 0x0D-0x0E read FF FF) | Power cycle (battery off 10 s). The robot now detects it: `sensor_stuck`, motors off | Fixed 2026-12-05; cause of lock-up open |
| FR settles 20-35° off on the course | Unknown; not its band tops | Next: twist learning | Open |
| Every wheel freezes ~0.5 s at once | The Pi's I2C driver waits ~0.5 s to recover a bus after motor noise | None yet: shortening the kernel timeout hung the Pi | Open |

## What was ruled out, and how

| Suspect | Test | Result |
|---|---|---|
| A software change since the motors last worked | The Nov 25 code (commit 87de976, the docs' "all four wheels steer") put back on the Pi and the same wheel test run | Same failures on the old code. The Pi's own copy of the newer code is in `~/robot-backup-2026-12-04`. |
| A settings change | Every saved `robot_config.json.bak*` on the Pi compared with the live file | Identical to Nov 27 apart from the HB3 AIN2 pin 12 fix |
| Pi pins not driven | Each motor commanded forward / reverse / stop; the kernel's PWM state and direction-pin level read back | 16 of 16 pins correct (duty, polarity normal, direction low forward / high reverse) |
| Pin routing | PIO mux registers read directly | Every speed pin on its PWM function, every direction pin an output |
| HB1 wiring | Checked by hand | Correct (AIN1 → 29, BIN1 → 33) |
| HB2 wiring | Checked by hand | All wires sound |
| FL gear binding | FL steering turned by hand through a full circle | Even friction all the way round; the smoothest module |
| Board overheating | 4 s of full-speed steering on FL and FR (FL turned 4543°), then a 0.3 s nudge on every wheel every 10 s | Every wheel answered every nudge at once: no thermal shutdown |
| Low battery | Battery fully charged at the start of the session | See "Battery watch" |

The Nov 27 logs on the Pi (`~/steer.txt`) show the robot never had all four wheels steering
reliably both ways: FL steered in one pass and not the next two, FR died in the third pass, and BR
steered the wrong way then too.

## Starting power, both motors pushing (2026-12-04)

`power_scan` steps both motors of a wheel up together (forward-running motor / reverse-running
motor, raw duty) and reports the first step that turns the wheel more than 20° in 0.5 s.

| Wheel | Steer + starts at | Steer − starts at |
|---|---|---|
| FL (M3 + M2) | 0.66 / 0.22 | 0.63 / 0.19 |
| FR (M4 + M5) | 0.60 / 0.16 | 0.63 / 0.19 |
| BL (M1 + M8) | 0.60 / 0.16 | 0.57 / 0.13 |
| BR (M7 + M6, before the swap) | 0.63 / 0.19 (wrong way) | 0.63 / 0.19 (wrong way) |

The wheels go from still to over 100° in 0.5 s within one 0.03 step: the motors have almost no
usable slow range, which is why burst mode exists.

## Bands now on the Pi (2026-12-05)

From the fresh-battery pair map: every motor forward 0.66-0.72 / reverse 0.22-0.28 (a matched pair at
each command), except FR's M4 and M5 at forward 0.66-0.69 / reverse 0.22-0.25: FR cut out at full power
(0.72/0.28) even after a 1 s rest. Backups of each earlier set on the Pi: `robot_config.json.bak-before-*`.

## Reversing a spinning motor (2026-12-05)

A wheel steered at full power for 0.25 s and then told to steer back turned back by this many degrees in
the next 0.4 s (3 tries each):

| Wheel | Instantly | After 50 ms coast | After 100 ms brake | After 0.2 s coast | After 0.5 s | After 1 s |
|---|---|---|---|---|---|---|
| FL | 376, 51, 25 | 77, -2, 15 | 1, 14, 26 | 649, 381, 548 | 591, 280, 338 | 551, 377, 445 |
| FR | -94, 6, -4 | 9, 4, 3 | 10, 1, 7 | 274, 17, 78 | 24, 18, 14 | 86, 186, 5 |
| BL | 138, -22, 129 | 469, 23, 614 | 723, -1, 349 | | | |
| BR | 327, 575, 436 | 602, 124, 466 | 536, 456, 236 | | | |

The rear wheels reverse at once. FL needs about 0.2 s to spin down first: a motor reversed while still
spinning adds its back-EMF to the supply and the current surge trips the H-bridge. FR is poor whatever
the rest, which is FR's own full-power limit (lower bands above).

New tuning `reverse_coast_ms` (Motors, default 0 = off): a motor that was really driving (at or above its
band start) coasts this long before it may drive the other way. Tests: `tests/test_motor.py`.

## Trip points (`tools.power_scan --trip`, 2026-12-05)

One motor held a little above its band start, the other stepped up from rest in 0.3 s pulses (degrees
turned per step). Raw log: `~/top_scan.log` on the Pi.

- **Reverse** moves reliably from about 0.25-0.31 and **trips at 0.40-0.43 on every wheel** (movement
  collapses to under 15°).
- **Forward** is erratic: it collapses above about 0.75 on FR and BL and only works when its partner's
  reverse power is high enough.
- Results at the same power vary a lot from one pulse to the next: a brushed motor's start from rest
  depends on where its rotor stopped.

## Balance matters more than power (2026-12-05)

With every motor on forward 0.62-0.72 / reverse 0.25-0.37, 0.3 s steering nudges (`tools.nudge_check`,
command 0.6 = forward 0.68 / reverse 0.32) went the asked way only about half the time (23 of 48), on
every wheel, and FR barely moved. The same nudges through `set_raw()` at the same powers were no better
(8 of 24 against 12 of 24 through `set()`), so the robot's motor code isn't the cause: the power pair is.
At 0.63 forward / 0.19 reverse (`tools.power_scan`) every wheel steered the right way.

Reverse pushes much harder than forward at the same setting (forward coasts between PWM pulses, reverse
brakes). When reverse is too strong for its partner it drags the forward motor backward and the wheel
rolls instead of steering. The two bands must be matched: reverse just strong enough to balance forward.

Pair map (raw duties, both motors, 6 nudges of 0.3 s from rest per pair per wheel; right-way count and
mean degrees turned), old battery, after about 90 minutes of testing:

| Wheel | 0.63/0.19 | 0.66/0.19 | 0.66/0.22 | 0.69/0.22 | 0.69/0.25 | 0.72/0.25 | 0.68/0.32 |
|---|---|---|---|---|---|---|---|
| FL | 2/6, 51° | 4/6, 112° | 6/6, 165° | 5/6, 132° | 6/6, 145° | 6/6, 158° | 6/6, 166° |
| FR | 2/6, 56° | 5/6, 90° | 3/6, 95° | 2/6, 66° | **0/6, 1°** | **0/6, 1°** | **0/6, 1°** |
| BL | 6/6, 160° | 6/6, 165° | 5/6, 148° | 6/6, 176° | 6/6, 82° | 5/6, 105° | 6/6, 110° |
| BR | 1/6, 17° | 1/6, 28° | 5/6, 98° | 5/6, 129° | 6/6, 146° | 6/6, 141° | 6/6, 174° |

FR stops completely from 0.69/0.25 up: one of its motors trips there. FL and BR need at least
0.66/0.22. So FR needs its own lower band; the others are reliable from about 0.66/0.22 to 0.72/0.32.
The same 0.68/0.32 pair that scored 6/6 on FL here scored about half in the earlier nudge test, so
results drift during a session; the battery was swapped right after this map to rule it out.

## Sensor freeze

Every wheel would hold still for ~0.5 s at once. The kernel log (`~/kmsg.log`) shows the cause: when
motor noise corrupts an I2C transfer, the Orange Pi's TWI driver reports "Bus error", then waits
~0.5-0.6 s before "STOP failed! (Timeout)" and recovers. During that wait the sensor's reading goes
stale and the module holds the wheel still. The log held 2.5 million I2C error lines; most recover in
milliseconds, the "STOP failed" ones are the freezes.

For comparison, a 30 s run at the default timeout with FL and BL steering back and forth gave only 3-8
short stale stretches per encoder, none over 0.01 s: the long freezes are occasional, not constant.

**Do not shorten the kernel I2C timeout.** Setting `I2C_TIMEOUT` to 20 ms (ioctl 0x0702) on the encoder
buses while the motors ran hung the Pi completely within a minute: SSH stopped answering and the
last motor commands stayed on, so FL and BL stalled for several minutes until the battery was switched
off. Kernel, driver and system settings must never be changed in a test that also drives motors.

## Stall guard (robot code, 2026-12-05)

There is no current sensing, so nothing noticed a stalled motor. `DiffSwerveModule` now cuts a wheel's
motors for `STALL_REST_S` (1 s) when it has been pushed to steer (at least 0.15 of steering, more than
10° off its target) for `STALL_S` (2 s) without turning 5° on fresh readings, then tries again. Holding a
wheel on target never counts. Each cut is logged and counted in the module telemetry (`stalls`).
Tests: `tests/test_stall_guard.py`. It can't help if the Pi itself hangs: then only the battery switch
stops the motors.

## Steering course on the robot

`tools.real_steering` drives the simulator scorer's course (9 moves of 1.5 s) on the real robot,
wheels in the air, and prints each wheel's settle time and average error per move. Overrides apply
to one run only and are not saved.

Baseline after the band and BR fixes (`steer_kp` 1.1, `steer_limit` 0.4, `course_keeping` 0.5):
average error FL 27°, FR 13°, BL 16°, BR 19°; runs vary a lot from one to the next.

Single runs vary too much to compare settings (the same settings scored FL 10° on one run and 21° on
the next), so settings are compared over several runs, interleaved. With the matched bands and fresh
battery, 5 rounds each (average error over the runs, degrees):

| Settings | FL | FR | BL | BR | All | Settle (s) |
|---|---|---|---|---|---|---|
| kP 1.1, limit 0.4 (old) | 39.8 | 34.6 | 22.8 | 15.2 | 28.1 | 1.44-1.50 |
| kP 4, limit 1 | 36.8 | 31.8 | 24.2 | **0.8** | **23.4** | 0.47-1.33 |
| kP 4, limit 1, reverse coast 200 ms | 35.8 | 30.5 | 29.0 | 8.5 | 25.9 | 0.95-1.36 |

kP 4 with steering limit 1 is saved on the Pi (backup `robot_config.json.bak-before-kp4`). The reverse
coast gave no measurable gain on the course and stays off. Earlier traces showed why a low kP fails:
with kP 1.1 a 10° error while driving asked for a power difference of only ~0.03 between the two motors,
too little to overcome two motors that aren't equal.

The front wheels' error grew through the session: about 10° in the first runs on the fresh battery,
30-40° after about 4 minutes of almost continuous steering.

**Not heat (2026-12-05).** One run after a 5-minute rest scored FL 5°, FR 10°, which looked like heat.
Rest did not repeat it: runs with 60 s rests between them scored 13-41° on the front wheels, and a
second 5-minute rest gave FL 49°. The good run was ordinary run-to-run variance.

**FL's sensor chip was stuck (2026-12-05).** Two course runs in a row gave FL exactly the same errors on
every move (83, 7, 52, 38, 7, 73, 38, 63, 83°), and `nudge_check` turned FL by exactly 0° each time. The
FL wheel was then turned by hand while `tools.encoder_monitor` recorded: the raw reading stayed at
1910 for 45 s. The 45T encoder gear turned and its magnet was in place and centered. The chip still
answered on its I2C bus, but read registers 0x0D-0x0E as `FF FF` where the other three chips read
`00 00`. After a full power cycle (Pi shut down, battery off 10 s), FL's registers matched the others
and the reading followed the wheel through its whole range. So the MT6701 had locked up and kept
reporting one angle; the robot then held FL at a wrong angle, pushing against a target it could
never see. FL's error had been growing all evening, which fits the chip sticking for longer and
longer before sticking for good. Why it locked up is not known yet (the I2C bus errors from motor
noise are a suspect). The user also felt extra friction in FL's steering, which went away after
turning it a few times.

The robot code now spots this (see "Stuck sensor" below).

With all four sensors working, single runs scored:

| Run | FL | FR | BL | BR |
|---|---|---|---|---|
| 1 | 2 | 20 | 2 | 2 |
| 2 | 13 | 35 | 5 | 7 |

**FR is now the weakest wheel.** In `nudge_check` it turns 18-37° against 50-80° for the others. Raising
its band tops to the other motors' 0.72/0.28 made no difference over 3 interleaved runs each (about 29°
either way), so its lower tops are not the cause. Twist learning (`twist_learn_rate`, off by default,
no saved `steer_twist`) is the next thing to try. That test was stopped before it finished.

## Session 2026-12-05 (morning, user away)

**FR stopped steering altogether.** `preflight` passed all four sensor chips, but FR turned only ±2°
per nudge (the right way each time). `power_scan` found no starting power up to 0.72/0.28 in either
direction, where it started at about 0.66/0.22 the evening before; FL, BL and BR started at
0.60-0.69 as usual. The pin settings were identical to the previous night's backup. FR's motors sit
on two different boards (M4 on HB2 A, M5 on HB3 B) whose other channels still drive FL and BR, so a
board or power fault would need two channels failing at once. The likeliest cause is mechanical
binding in the FR module (FR was already the weakest wheel, and FL had friction the night before
that went away after turning it by hand). Not checked by hand yet. FR was left unpowered for the
rest of the session (`--skip FR`) so it wasn't stalled over and over.

**Integral term, 4 interleaved rounds (FR off), average error in degrees:**

| Setting | FL | BL | BR | All 3 |
|---|---|---|---|---|
| saved (`steer_ki` 0) | 14.8 | 7.8 | 16.0 | 12.8 |
| `steer_ki=2 steer_izone_deg=40` | 15.0 | 6.0 | 15.3 | 12.1 |
| `steer_ki=5 steer_izone_deg=40` | 25.3 | 14.5 | 29.0 | 22.9 |

kI 5 is clearly worse. kI 2 is the same as the saved settings within the noise, so nothing was
changed on the Pi. Errors rose for every setting from round 1 to round 4 (FL 9 → 23 on the saved
settings), over about 4 minutes of steering: the same drift as on 2026-12-04, still unexplained.
In round 4 all four encoders stopped answering at once for a moment and came back (the I2C freeze
again). The test was stopped by the user after round 4 of 5.

**Rolling gain and twist learning, 2 interleaved rounds (FR off):** saved 12.3°, `steer_kp_rolling=1.5`
28.2° (clearly worse), `twist_learn_rate=1` 13.6° (no gain). Nothing changed. That run stopped itself
when FL's encoder dropped out for over a second (the I2C freeze); FL's chip checked fine afterwards,
so `ab_course` now only reports a brief dropout and stops only for a stuck reading.

**The slide over a session is about rest, not settings.** Blocks of 5 back-to-back runs, each after
a 4-5 minute rest (FR off; error in degrees, FL / BL / BR):

| Block | Round 1 | Round 5 | Block average |
|---|---|---|---|
| Saved settings | 2 / 1 / 14 | 8 / 11 / 21 | 11.0 |
| 2 runs after a 5-minute rest | 1 / 2 / 3 | (round 2) 5 / 4 / 2 | **2.8** |
| `steer_limit=0.7` | 7 / 5 / 5 | 23 / 9 / 6 | 11.4 |
| Band tops 0.69 / 0.25 | 9 / 1 / 17 | 13 / 7 / 26 | 10.3 |
| **Steering only, no rolling** | 9 / 5 / 21 | 1 / 3 / 5 | 10.7 (FL 5.0, BL 4.7, BR 22.5) |

Traces (`--trace-dir`) show what a bad run is: the steering command at full (~1.0, or 0.7 with the
lower limit) while the wheel doesn't move at all (median 0 deg/s over the far-off loops), against
80-340 deg/s in good runs. Asking for less peak power didn't stop it. With steering only, FL and BL
stayed good for all 5 runs: their slide comes from steering *while rolling*. BR stuck often even
steering only (99% of one run far off with full push, 3 stall cut-offs in the block), the way FR
looked the evening before it stopped altogether. Motor tests were stopped there to avoid stalling BR
further, until FR and BR have been turned by hand.

## Stuck sensor (robot code, 2026-12-05)

A jammed wheel still flexes a count or two under a hard push; a locked-up chip repeats exactly the
same number. The stall guard now records the lowest and highest raw reading during each push. After
`STUCK_AFTER` (3) stall cuts in a row without a single count of change, the module sets
`sensor_stuck`, logs an error, and keeps its motors off until the reading changes again (turning the
wheel by hand clears it if the chip is fine). Telemetry carries `sensor_stuck`, and the driver station
shows the encoder in red with "Reading stuck on one value: turn the wheel by hand; if it still doesn't
change, power-cycle the robot (battery off 10 s)". Tests: `tests/test_stall_guard.py`.

## Battery watch

There is no battery voltage sensor. A tiring battery shows up as the starting power creeping up:
re-run `power_scan` and compare with the table above. A rise of a full step (0.03) on every wheel
at once, with nothing else changed, points at the battery.

**Runtime (2026-12-04):** the 3S battery went from 12.6 V (full) to 11.2 V (about 3.73 V a cell, nearly
empty) in about 2 h 15 min of a test session. The Pi runs off the battery the whole time, through the
hub, and the motors ran in short tests plus one accidental 5-10 minute stall. Rule of thumb: **swap
after about 1 h 30 min of testing** (around 11.6 V), sooner after long motor runs; never run below about
11.1 V. Because the Pi runs off the battery, the Pi's `uptime` is the battery's time on. Shut the Pi
down (`sudo poweroff`) before swapping.

The power-pair map was repeated straight after the swap to see what the tired battery had cost:

| Pair (fwd/rev) | 0.63/0.19 | 0.66/0.19 | 0.66/0.22 | 0.69/0.22 | 0.69/0.25 | 0.72/0.25 | 0.68/0.32 |
|---|---|---|---|---|---|---|---|
| Old battery, right of 24 | 11 | 16 | 19 | 18 | 18 | 17 | 18 |
| Fresh battery, right of 24 | 13 | 17 | 22 | 21 | 20 | 23 | 20 |

On the tired battery FR stopped completely from 0.69/0.25 up (its board cutting out as the voltage
sagged); on the fresh one it steered 5-6 of 6 there. A tired battery makes the H-bridges cut out sooner.
