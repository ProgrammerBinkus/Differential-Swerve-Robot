# Orange Pi: setup from scratch, everyday use, and recovery

Everything needed to rebuild the robot's Orange Pi 4 Pro from a blank SD card, keep its code up to date,
and diagnose or rescue a Pi that stops booting. The wiring itself is on the two wiring sheets in this
folder: open them in a browser.

- [`wiring-sheet-E-01.html`](wiring-sheet-E-01.html): plan view, power, current budget and parts to add
  (rev A). Its pin map is older: **E-02 is the current pin assignment.**
- [`wiring-sheet-E-02.html`](wiring-sheet-E-02.html): every pin and conductor (rev D, 2026-11-20), with the
  H-bridge inputs paired on side-by-side header pins for 2-pin connectors.

## What the scripts are

| File | Runs on | What it does |
|---|---|---|
| `pi_setup/image/prepare_image.sh` | WSL, before flashing | Adds this PC's SSH key, your Wi-Fi and the robot code to a downloaded image |
| `pi_setup/image/wifi.nmconnection.example` | | Template for the Wi-Fi file (copy it, fill it in, never commit it) |
| `pi_setup/setup.sh` | Pi, once | Packages, I2C/PWM overlays, text console, HDMI fix, robot venv, reboot |
| `pi_setup/perms.sh` | Pi, once | Lets `orangepi` use I2C and GPIO without sudo |
| `pi_setup/finish.sh` | Pi, once | PWM permissions, the `orangepi4pro.local` name, the `swerve-robot` service |
| `pi_setup/hdmi-fix/` | | HDMI fix installed by `setup.sh` (from CheezeCS/armbian-a733-gpu, MIT) |
| `pi_setup/overlays/i2c-100khz.dts` | | Runs the encoder I2C buses at 100 kHz (installed by `setup.sh`; `i2c_speed.sh` adds it to an older setup) |
| `pi_setup/sudoers.sh` | Pi, once | The password-free rules: the robot service's start/stop/restart, and power off |
| `pi_setup/sync.ps1` | this PC | Copies the code to the Pi, updates its H-bridge pins, restarts the robot |
| `pi_setup/find_pi.ps1` | this PC | Finds the Pi on the Wi-Fi when `orangepi4pro.local` doesn't answer |
| `tools/link_check.py` | this PC | Checks the PC ↔ robot link the way the driver station uses it |
| `pi_setup/card/backup_card.ps1` | this PC (admin) | Copies a whole SD card into an image file, read-only |
| `pi_setup/card/inspect_card.sh` | WSL | Checks a card copy: filesystem, boot files, when it last booted |
| `pi_setup/card/shrink_image.sh` | WSL | Repairs a card copy and shrinks it into an image for any 8 GB+ card |

The WSL steps need the Linux layer in Windows: `wsl --install -d Ubuntu-24.04` once (it restarts
Windows). Windows itself can't read the Pi's ext4 filesystem. To remove it later:
`wsl --unregister Ubuntu-24.04`.

## Setting up a new card

1. **Download the image.** Orange Pi's official download page for the Orange Pi 4 Pro, Debian 12
   (Bookworm), kernel 6.6: `Orangepi4pro_1.0.8_debian_bookworm_desktop_xfce_linux6.6.98`. Unpack the `.7z`
   to get the `.img`. The robot needs Python 3.11+, so don't use the Ubuntu 22.04 (Jammy) image.
2. **SSH key on this PC** (once): `ssh-keygen -t ed25519` in PowerShell, accept the defaults.
3. **Wi-Fi file:** copy `pi_setup/image/wifi.nmconnection.example` to somewhere outside the repo, for
   example `Downloads\robot-wifi.nmconnection`, and fill in `ssid=` and `psk=`.
4. **Prepare the image** in WSL, from the project folder:
   ```bash
   sudo bash pi_setup/image/prepare_image.sh /mnt/c/Users/<you>/Downloads/<image>.img \
       /mnt/c/Users/<you>/.ssh/id_ed25519.pub /mnt/c/Users/<you>/Downloads/robot-wifi.nmconnection
   ```
   Then delete the Wi-Fi file: it holds the password in plain text.
5. **Flash** with Raspberry Pi Imager: *Choose OS → Use custom* → the `.img`, *Choose Storage* → the
   card. Say **No** to customising settings. If Windows offers to format the card afterwards, cancel.
6. **First boot:** card in the Pi, power on, wait 2–3 minutes. Then find it:
   `powershell -ExecutionPolicy Bypass -File pi_setup\find_pi.ps1`.
7. **Run the setup scripts.** Each asks for the Pi's password (`orangepi` on a fresh image); type it
   yourself. Use the IP from step 6 until `finish.sh` has set up the `.local` name:
   ```powershell
   ssh -t orangepi@<ip> "sudo bash ~/'Differential Swerve Chassis'/pi_setup/setup.sh"
   ssh -t orangepi@<ip> "sudo bash ~/'Differential Swerve Chassis'/pi_setup/perms.sh"
   ssh -t orangepi@<ip> "sudo bash ~/'Differential Swerve Chassis'/pi_setup/finish.sh"
   ```
   `setup.sh` reboots the Pi at the end; wait a minute before `perms.sh`.
8. **Check it:** `python -m tools.link_check orangepi4pro.local`, then the hardware steps in the README
   (`tools.probe_hardware`, `tools.encoder_monitor`, `tools.motor_test`). `probe_hardware` and
   `motor_test` pause the `swerve-robot` service while they run (it holds the pins) and start it again.

## Everyday use

- **Update the code on the Pi:** `powershell -ExecutionPolicy Bypass -File pi_setup\sync.ps1`. It keeps
  the Pi's `robot_config.json` (mapping, offsets, tuning) but always takes the H-bridge pins from
  `common/config.py`, since those only change when the robot is rewired.
- **Robot log:** `ssh orangepi@orangepi4pro.local journalctl -u swerve-robot -f`
- **Shut down before cutting power** when you can: `ssh -t orangepi@orangepi4pro.local "sudo poweroff"`.
  Cutting the battery while Linux is writing leaves damaged files behind (usually only logs).

## What the LEDs mean

- **Red:** the board has power.
- **Green blinking:** Linux is running (a heartbeat). No blinking green means Linux never started.

**HDMI on this image:** the display driver gives up on HDMI for good if the monitor briefly drops its
signal at start-up, and nothing appears before Linux loads (20–30 s in). `setup.sh` installs a fix and
boots to a text console. On a freshly flashed card the fix isn't there yet, so use SSH instead.

## Power rules

- Only header pins 2 and 4 take 5 V. Every other pin is 3.3 V and is damaged by 5 V.
- **Never** connect the Pi's USB-C supply while the hub powers it through the header.
- **Reversed battery leads can destroy the 5 V regulator and the Pi.** A cheap buck converter has no
  reverse-polarity protection. Use keyed connectors (XT60), an inline fuse, and ideally an ideal-diode or
  P-MOSFET reverse-polarity stage. After any reversal, measure the regulator's output with nothing
  connected before plugging the Pi back in.
- **The Pi's ground must be tied to the battery ground**, even when the Pi runs from USB-C. Without it
  the H-bridges can't read the Pi's signals at all: motors twitch and hum but never respond. If the
  header connector on pins 2/4/6 is unplugged for USB power, keep pin 6 (ground) connected on its own.
- **Boot the Pi before switching the battery on, and switch it off before unplugging the Pi.** Until the
  robot program starts (15-20 s after power-up), nothing drives the H-bridge inputs. The boards' own
  1.1 kΩ pull-ups then hold every direction input high, which is full reverse: the wheels spin hard.
- **Fit the Wi-Fi antenna.** Without it the signal is so weak that motor noise knocks the Pi off the
  network whenever the battery is on, and it doesn't come back until the Pi is replugged.

## When the motors don't move

See also [motor-findings-2026-12.md](motor-findings-2026-12.md): power bands, H-bridge trip points, the
stall guard, and a sensor chip that locks up on one angle (fixed by a power cycle).

1. **No shared ground** (above): every motor hums or twitches and none follows a command.
2. **A loose header connector.** Measure each board input with the robot idle (battery off, probe on
   ground): all of them should read 0 V. One reading about 2.9 V is floating up through the board's
   pull-up: its connector isn't gripping the pin, or the Pi pin is dead. Header pin 15 (PK24) stopped
   driving on this Pi, so HB2 A's direction moved to pin 13.
3. **The H-bridge cuts out.** These motors are about 1.5 Ω, so a stalled or just-starting motor asks for
   ~8 A, past the AT8236's 4.2 A trip; it shuts off and retries every few ms (a hum, no movement). The
   motor code ramps power up ("Motor soft start" in Tuning) so the motor spins up first.
4. **The two directions aren't equally strong.** Forward (direction pin low) lets the current die between
   PWM pulses, reverse keeps it flowing, so reverse pushes much harder at the same duty and forward does
   little below ~60%. The Tuning tab's power bands map each direction onto the duty range where it
   works; on the AT8236 boards that's about 60-78% forward and 15-40% reverse (from a slow ramp test),
   and above that the chip's 4.2 A overcurrent trip cuts the motor out (it hums).
5. **Stiff mechanics.** One motor turning a module with its partner braked has to overcome all of the
   module's friction: a module that's stiff by hand won't move in the motor check.

For a motor that won't respond one way, `venv/bin/python -m tools.direction_check M6 M7` (any motor and
its partner) sweeps it from rest in both directions with the partner braked and says which of these it
is: a direction wire that isn't switching, no drive at all, a power band in the wrong place, the PWM
frequency, or encoder noise (docs/robot-test-plan.md, Step 0).

### Where the motors stood on 2026-11-25

The AT8236 boards are small for these motors (their 4.2 A overcurrent trip against an ~8 A stall), so
each motor only works inside a narrow duty band. The Pi's `robot_config.json` holds what the bench tests found
(a backup in case the card dies):

- **Motors:** HB1-HB3 have A and B swapped against the wiring sheet: M1 HB1.B, M2 HB1.A, M3 HB2.B,
  M4 HB2.A, M5 HB3.B, M6 HB3.A, M7 HB4.A, M8 HB4.B.
- **Modules:** FL M3 + M2, FR M5 + M4, BR M7 + M6 (each swapped so steering is counter-clockwise
  positive), BL M1 + M8; every encoder inverted; no motor inverts yet. Zero offsets FL 11431, FR 14589,
  BL 7757, BR 6290, set before the pinion gears were replaced, so redo Swerve Set Zero.
- **Tuning:** shared power bands forward 0.60-0.78, reverse 0.15-0.40, motor soft start 5/s.
- **Per-motor bands** (`motor_bands`, from single-motor ramp tests before the new pinions): M1 forward
  0.64-0.76 / reverse 0.21-0.36, M2 0.62-0.79 / 0.15-0.33, M3 0.61-0.73 / 0.24-0.39, M4 0.64-0.70 /
  0.17-0.30, M7 reverse 0.20-0.60, M8 reverse 0.38-0.65.

HB3 AIN1 (M6's speed) had been plugged onto header pin 30, a ground, instead of 32: with it moved,
all four wheels steer. With the new pinion gears, single-motor tests (partner coasting) barely move
any wheel, since one motor now has to turn its partner through tighter gears; measure per wheel, both
motors together, instead.

Still open: which way each wheel rolls on pure drive (sets the invert flags, with the wheels zeroed
first), and M8 (HB4 B), which never moves forward, so the back-left drifts when driving.

### What the AT8236 datasheet says (researched 2026-11-30)

The AT8236 is a copy of TI's DRV8870 (same pinout: 1 GND, 2 IN2, 3 IN1, 4 VREF, 5 VM, 6 OUT1, 7 ISEN,
8 OUT2, and the same wording), so [TI's DRV8870 datasheet](https://www.ti.com/lit/gpn/DRV8870) applies.

- **The current limit is the 4.2 A overcurrent trip, not a 2 A limit.** The chip's adjustable limit is
  VREF / (10 × R_ISEN). These boards use 0.015 Ω sense resistors (R1 and R2, marked R015) and feed VREF
  3.3 V from the board's VCC pin, which sets it at 22 A: it never acts. So a stalled motor reaches the
  fixed 4.2 A trip, the chip switches off for ~4 ms and retries: the hum. No resistor moves that trip.
- **Resistor option (not done):** 0.1 Ω (R100, 2512 size, 2 W) in place of R1/R2 would set the adjustable
  limit to 3.3 A. The chip would then hold the current there and keep driving (chopping) instead of
  tripping, so pushing past a band's top would give steady capped force rather than a hum. It wouldn't
  make forward stronger or give more than ~3.3 A.
- **Why forward is weak:** TI says drive/brake PWM (slow decay) works best. Reverse gets that (IN2 high,
  PWM on IN1); forward gets drive/coast (fast decay) because only IN1 carries PWM. Fixing that would need
  PWM on IN2 too.
- **PWM frequency:** 0-100 kHz is allowed. When the chip limits current it brakes for a fixed ~30 µs,
  more than half a 20 kHz cycle. With both inputs low for ~1.2 ms the chip sleeps, so at low
  frequencies forward (which coasts between pulses) may sleep between pulses.

Software workarounds for the dead zone (both off by default):

- **Burst mode** (Tuning: "Burst mode below", "Burst period"): small commands run the motor in short
  bursts at its smallest working power, so wheels can move slower than the motors' smallest steady speed.
  On the Real-motor sim, 0.15 and 40 ms cut steering settle time from ~1.0 s to ~0.67 s.
- **Low PWM frequency:** `pwm_frequency_hz` may now go down to 20 Hz. `python -m tools.slow_steer FL`
  measures one wheel's slowest steering speed at 20 kHz, 2 kHz, 500, 200 and 100 Hz (and `--burst 0.15,40`
  with burst mode) without changing the Pi's config.

## When the encoders or IMU don't answer

`venv/bin/python -m tools.probe_hardware` says which ones. In order of how often each has bitten:

1. **The encoder's IIC jumper isn't bridged.** These MT6701 boards ship in ABZ mode: their SDA/SCL pads
   are then A/B pulse outputs that the chip drives, so nothing on that bus answers, and an IMU sharing
   the bus is jammed too. Bridge the two pads by the "IIC" arrow, then check VCC to GND doesn't beep.
2. **The bus speed.** The encoder boards have no pull-up resistors, so the buses rely on the Pi's weak
   internal ones and must run at 100 kHz (`cat /sys/bus/i2c/devices/i2c-2/device/of_node/clock-frequency
   | od -An -tu4 --endian=big` should say 100000). Runs longer than ~30 cm may need real 4.7 kΩ pull-ups
   from SDA and SCL to 3.3 V.
3. **The robot looks on the wrong bus.** The IMU is wired onto E3's run (I2C2, pins 19/23); the
   Mapping tab's IMU bus must say `/dev/i2c-2`.
4. **Wiring:** 3.3 V at the board (measured from a Pi ground pin), SDA/SCL continuity to the right header
   pins, and SDA not touching SCL.

**Power-cut losses:** cutting the battery while the Pi runs can lose any file written in the last few
minutes (this image writes to the card in batches). The robot's own config is always forced to the card
when saved, but use **Power off Pi** before switching off anyway.

## When the Pi won't boot

1. **Look at the LEDs.** Red off: no power reaching the board. Red on but no green blinking: power is
   there, Linux isn't starting.
2. **Measure the rails.** Meter on DC volts, black probe on pin 6 (GND): pin 2 should read about 5 V and
   pin 1 about 3.3 V. Push a female dupont jumper onto each pin and probe its other end, so a slipping
   probe can't short pin 1 to pin 2.
3. **Try known-good power:** the Pi's own USB-C supply with the header's 5 V wires unplugged.
4. **Check the card** on this PC (below). If the card is fine and the board still won't start on good
   power, flash a second card. If that fails too, the board is damaged.
5. **Definitive test:** a 3.3 V USB-to-serial adapter (CH340 or CP2102) on the debug UART shows every
   message from power-on, and so whether the boot loader runs at all.

### Checking and rescuing the SD card

WSL can't attach a USB card reader directly, so copy the card into a file first. The copy only reads the
card.

1. Card in the reader. Find its disk number with `Get-Disk` (the 15 GB "Generic Mass-Storage" one), then
   in PowerShell (Windows asks for admin approval):
   ```powershell
   Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<project>\pi_setup\card\backup_card.ps1" -Out C:\pi\card.img -Disk 1'
   ```
   It takes 10–45 minutes depending on the reader and writes a progress log next to the image. If the
   log shows a run of read errors, the reader dropped off USB: run it again with `-StartGB` a little
   before where they started. Leave the card alone while it runs.
2. Inspect the copy in WSL: `sudo bash pi_setup/card/inspect_card.sh /mnt/c/pi/card.img`.
   - **Last mount time** is the last boot that reached Linux. If it's long before the failed boots, the
     board never got as far as Linux.
   - After a power cut, `e2fsck` lists errors in `/var/log` and wrong free counts, and the
     `needs_recovery` feature is set. The Pi's own boot repairs these, so they don't stop it booting.
   - The boot files should all be present: `uImage` and `uInitrd` start `27051956`, the `.dtb` and every
     overlay `d00dfeed`.
3. **Make a flashable image** from the copy (work on a copy of it, since this edits in place):
   ```bash
   cp /mnt/c/pi/card.img /mnt/c/pi/robot.img
   sudo bash pi_setup/card/shrink_image.sh /mnt/c/pi/robot.img 6
   ```
   It repairs the filesystem, shrinks it to 6 GiB and switches Orange Pi's first-boot resize back on.
   Flash `robot.img` to any 8 GB+ card. On first boot the Pi grows it to fill the card and reboots once
   (allow about 3 minutes). It is the same system: Wi-Fi, SSH key, setup and robot service included.
