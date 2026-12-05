# Robot test plan: steering and driving fixes

Everything here was prepared while the robot was away, and has only been tried on the Real-motor sim
(`python -m tools.sim_steering`), a model fitted to the bench tests. The robot has the final say. Every
fix is **off by default**, so the robot behaves exactly as before until a setting is changed, and each
one can be switched back off on the Tuning tab.

## Before you start

1. Lift the robot so **all four wheels are off the ground**.
2. Turn on the **Pi first**, then the **battery**. Fit the Wi-Fi antenna.
3. Copy the new code to the Pi (the new driver station can't save tuning to the old code):
   ```powershell
   powershell -ExecutionPolicy Bypass -File pi_setup\sync.ps1
   ```
   It restarts the robot program; nothing moves.
4. Open the driver station, pick **Robot**, and check all four wheels show an angle.
5. Write down the current Tuning tab values (or screenshot it), so you can go back.

## What the sim predicts

Scores from `python -m tools.sim_steering --seeds 6 --laps 3` on the corrected sim of 2026-12-01 (motors
follow the robot's own bands within ±10%, wheels on the floor with tyre scrub), each row adding one fix to
the row above. Lower is better everywhere:

| Settings | Settle | Error | Wobble | Overshoot | Never settled | Drift when driving straight |
|---|---|---|---|---|---|---|
| Robot's current tuning (kP 1.1, limit 0.4) | 1.15 s | 4.8° | 2.0° | 12.7° | 64% | 11.0°/s |
| + new PID (kP 4, kI 5, kD 0.25, limit 0.5, kI zone 10°) | 0.64 s | 1.2° | 3.1° | 4.2° | 13% | 14.0°/s |
| + burst mode (0.2, 40 ms) | 0.48 s | 0.9° | 1.0° | 4.7° | 5% | 9.6°/s |
| + soft start from band start | 0.37 s | 0.7° | 0.5° | 3.1° | 3% | 9.4°/s |
| + heading hold 0.02 (the starting values) | 0.68 s | 1.9° | 2.7° | 5.2° | 5% | 3.5°/s |
| + kP while rolling 1.5, twist learning 2 | 0.57 s | 1.2° | 2.1° | 4.9° | 1% | 2.5°/s |

The heading hold trades some wheel accuracy (the wheels keep shifting slightly to correct the heading)
for driving straight.

## Step 0: Why M6 does nothing one way (about 8 minutes, back-right only)

**What we know** (Nov 25-27 tests; docs/orange-pi.md):
- M6 (HB3 A) is back-right's motor B, with M7. Back-right steers one way with **M6 forward + M7 reverse**,
  the other way with **M6 reverse + M7 forward**.
- M6 never moved at all until Nov 26: its speed wire (HB3 AIN1) was on header pin 30, a ground. Moving it
  to pin 32 got it turning.
- **Forward**, M6 doesn't move until about 0.70 duty (weak, like every motor on these boards: forward
  coasts between PWM pulses). Its band was 0.60-0.72, so most forward commands did nothing; it's now
  0.72-0.85, but that start was never measured, only guessed from one sweep.
- **Reverse**, M6 is fastest at about 0.13 and *slows down* above that (the board's 4.2 A cut-out). Its
  band is 0.08-0.14. It also makes the worst electrical noise in reverse: the pair check got no
  readings at all for M7 forward + M6 reverse.
- M7 reverse jumps from nothing at 0.33 to very fast at 0.44 (a cliff); its band is 0.34-0.38.
- Single-motor tests misled us twice, because with the partner coasting one motor mostly spins its
  partner. And all of this was measured before BR was freed up (it was seized until Nov 30).

**The test** brakes the partner so every turn of the tested motor shows on the steering encoder, starts
the motor from rest at a row of duties in each direction, and repeats at 20 kHz, 1 kHz and 200 Hz:
```bash
cd ~/robot && venv/bin/python -m tools.direction_check M6 M7
```
It prints, per motor and direction, where the motor starts moving, where it's fastest, where it fades,
and how many encoder readings its noise blanked, then checks the robot's band against them. It changes
nothing; results save to `~/direction_check.json`. (`--sim` dry-runs it on the Real-motor sim.)

**What to do with the answer**, first match wins:

| The tool says | Cause | Fix |
|---|---|---|
| "turns the SAME way for forward and reverse" | M6's direction wire (HB3 AIN2) isn't switching | Measure it (0 V forward, 3.3 V reverse) and reseat the wire / move the pin, like pin 15 and pin 30 before |
| "never moved forward (or reverse) at any duty" | No drive in that direction at all | Same wire checks on AIN1 and AIN2; then swap M6's two motor leads with another channel's to tell motor from board |
| "Band starts at ... but M6 only moves from ..." | The band leaves small commands dead | Claude sets `motor_bands.M6` to the suggested band |
| "Band goes up to ..., past where M6 fades" | Big commands trip the board and hum | Same: the suggested band stops short of the fade |
| "... Hz evens out the two directions best" | Fast decay starving forward | Set `pwm_frequency_hz` to it, then redo every motor's band with `tools.tune_wheels` (bands were all measured at 20 kHz) |
| "noise blanked 40% ..." | M6's noise, not its power | Step 5 (hold through dropouts); a gentler `motor_bands.M6.ramp` |

Then check the pair together, as the robot drives it:
```bash
venv/bin/python -m tools.pair_check BR
venv/bin/python -m tools.steer_speed
```
Back-right is fixed when it steers both ways at a similar speed (steer_speed's verdict says `ok` for
both) and **Return to Zero** brings it back to 0° without overshooting. The same test works for back-left's
M8, which never moved forward on Nov 26: `python -m tools.direction_check M8 M1`.

## Step 1: How slowly can a wheel steer? (about 5 minutes per wheel)

On the Pi (or ask Claude to run it over SSH):
```bash
cd ~/robot && venv/bin/python -m tools.slow_steer FL
venv/bin/python -m tools.slow_steer FL --freqs 20000 --burst 0.15,40
```
The first run tries PWM frequencies of 20 kHz, 2 kHz, 500, 200 and 100 Hz. The second tries burst mode
at the normal 20 kHz. Results print and save to `~/slow_steer.json`. Look for the setting where:
- the wheel moves at the **smallest** command, and **slowly** (tens of °/s, not hundreds)
- the speed **rises steadily** as the command grows (the tool says "steady" or "UNEVEN")

If a low frequency wins, set `pwm_frequency_hz` in the Pi's `robot_config.json` to it (Claude can do
this) and restart the robot program. The power bands were measured at 20 kHz, so a new frequency may
need new bands (`tools.tune_wheels`) before step 2.

## Step 2: The new steering tuning (wheels still in the air)

On the Tuning tab, change one thing at a time and watch the **Steering** tab's graphs while steering
with the stick in different directions:

1. **Steer kP 4, kD 0.25, output limit 0.5.** Wheels should snap to new angles with little overshoot.
   If a wheel shakes or buzzes, lower kP (try 3) or raise kD a little.
2. **Steer kI 5, kI zone 10°.** Wheels should pull the last few degrees onto target. If they overshoot
   and swing back slowly, lower kI.
3. **Soft start from band start 1.** Wheels should react sooner. Listen for humming: if a motor hums
   where it didn't before, set it back to 0 (that motor's start power trips the board).
4. **Burst mode below 0.15, burst period 40 ms.** Small corrections become pulses, so wheels should hold
   their angle with less wobble. You may hear a faint ticking: that's the bursts. Try 0.25 if wobble remains.

Each enabled stretch saves a trace on the Pi (`~/robot/traces/`). Tell Claude which settings were on
when, and it can compare the traces with the sim.

## Step 3: On the floor

1. **Heading hold 0.02.** Drive straight forward, back and sideways without touching the turn stick.
   The robot should keep facing the same way. Too high and it wiggles side to side: lower it.
2. **Roll one direction only 1** (already in the code). Each wheel then only rolls with its motors in
   reverse, the AT8236's strong direction, and turns 180° instead of rolling the other way. Needs both
   of a wheel's motors inverted alike (FR and BR are; FL and BL aren't yet).

## Step 4: Steering gain while rolling, and twist learning (wheels in the air, then the floor)

Both are off by default. On the Real-motor sim, on top of the starting values, the pair below cut settle
time from 0.68 s to 0.57 s, average error from 1.9° to 1.2°, wobble from 2.7° to 2.1°, unsettled moves from
5% to 1% and straight-line drift from 3.5 to 2.5°/s (table above). The effect varied between runs, so treat
these as values to try, not a sure win.

1. **Steer kP while rolling 1.5.** kP grows to 1.5 × while a wheel rolls at half speed or more. The sim
   preferred *more* push while rolling, not less (0.5 was worst). If wheels shake while driving, lower it.
2. **Twist learning rate 2.** While driving straight-ish, each wheel learns the steady steering push that
   cancels its two motors pushing unequally, separately for rolling forward and backward, and applies it
   up front. Drive around for a minute, then disable: the Pi's log prints the learned values as
   `Learned wheel twist (...): {"FL": {"fwd": ..., "rev": ...}, ...}`. To keep them across restarts, copy
   that into `steer_twist` in the Pi's `robot_config.json` (Claude can do it). Values near the ±1 limit
   mean something is wrong with that wheel (wiring, a seized module), not a twist to keep.

## Step 5: Hold through dropouts (wheels in the air, then the floor)

When M6 or M8's noise locks an encoder's bus (up to ~0.7 s), that wheel has no angle. Today it coasts,
so the push that held it against its motors' twist switches off and it drifts, then has to catch up.
**Hold through dropouts 1** keeps a wheel's drive and its average holding push instead, but only if it was
settled within 5° of a target that hasn't moved; any other wheel still coasts. It never steers on the
stale angle. Use it with **steer output limit 0.7**, so a wheel with a weak motor (BL with M8) has push to
spare. On the sim this cut BL's spread driving sideways from 12° to about 2°, and on the full course the
worst error from 10.3° to 7.9° and unsettled moves from 7% to 1%.

The sim's dropouts are guessed in rate and in which wheel they hit. Before trusting this step, count
each wheel's real dropouts in the traces from steps 2 to 4 (next section), so the sim can be fitted to
the real rate.

## Checking the sim against the robot

Copy the traces (`~/robot/traces/*.csv`) and the Pi's `robot_config.json` to the laptop, then:
```powershell
venv\Scripts\python -m tools.replay_trace traces\*.csv --config robot_config.json
```
It gives the sim's motors exactly the power the real motors had, 0.1 s at a time, each stretch starting
from the real wheel's angle, and compares the steering speeds wheel by wheel ("close", "sim too fast",
"sim too slow", "turns the wrong way"). It also counts each wheel's dropouts: how many, how long, and how
often while M6 or M8 run. Those numbers set the sim's noise model, and the speed comparison says which
motors' profiles need refitting. Once every wheel reads "close", the sim's scores are worth trusting.

Traces now hold every control loop (200 a second). Older ones (50 a second) miss burst-mode pulses, so
replay them only for stretches with burst mode off.

## Course keeping (on by default, gently)

**Course keeping** (default 0.5) slows every wheel while any one is still turning toward its angle, so
a lagging wheel can't pull the robot off the commanded direction: all drives are multiplied by
cos(worst wheel's error) to this power. On the Real-motor sim (`tools.sim_steering`, which now also
reports "off course", sideways metres per move, and "speed"), it cut sideways drift by about 15% with the
old slower steering, but made no difference with steer limit 0.7 and hold through dropouts (2.8 cm a move
either way): those wheels already line up fast. Most of the drift left is the robot still carrying its
old speed into a new direction, which no wheel setting can cancel without drive encoders. It is on at a
gentle 0.5 (a wheel 30° off slows everyone to 93%; under 1% speed lost on the sim course). Raise it to 2
or 3 if the robot visibly swerves when changing direction; 0 turns it off.

## Going back

Set any value back to what you wrote down (the off values are 0, except kP, kD and the limit). Nothing
here changes the wiring or the motor mapping.

## Not done (needs parts or a decision)

- **Sense resistors:** replacing R1/R2 (0.015 Ω) with 0.1 Ω, 2 W, 2512 size gives a 3.3 A current limit
  that holds the motor at that current instead of tripping and humming. See docs/orange-pi.md.
- **Capacitors** (0.1 µF across M6 and M8's terminals) for the encoder noise.
