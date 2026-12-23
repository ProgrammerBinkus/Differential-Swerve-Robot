# UI map

## Window (every tab)

| Element | File |
|---|---|
| Header, title block, tab order, page switching | `station/app.py` |
| Connection switch, Robot and Input lights, Robot address box, Connect button | `station/app.py` |
| Minimize, maximize and close buttons | `station/titlebar.py` |
| Shared controls (cards, sliders, switches, tab bar, terminal) | `station/widgets.py` |
| Colors and fonts | `station/theme.py` |

## Drive

| Element | File |
|---|---|
| Page layout, layer switches, robot or field view | `station/views/drive_tab.py` |
| Part panel ("Click any part") | `station/views/drive_tab.py`, text from `station/parts.py` |
| Heading panel: field-relative switch, Set field forward | `station/views/drive_tab.py` |
| Control panel: Enable / Disable, Swerve Set Zero, Return to Zero, Power off Pi | `station/views/drive_tab.py` |
| Parts status and motor check button | `station/views/drive_tab.py`, status from `station/part_status.py` |
| Joysticks: readouts, sensitivity and deadzone sliders, Keyboard control | `station/views/drive_tab.py`, keys in `station/keyboard.py` |
| Robot Terminal: Show telemetry, Clear | `station/views/drive_tab.py` |
| Robot drawing | `station/views/robot_view.py` |
| Field drawing | `station/views/field_view.py` |
| Part positions and harness routes | `station/parts.py` |

## Steering

| Element | File |
|---|---|
| Steering graph per wheel, Time window, Pause / Resume, Clear | `station/views/steering_tab.py` |

## Motors

| Element | File |
|---|---|
| Enable / Disable, Stop all, On box and duty slider per motor, steering readouts | `station/views/motors_tab.py` |

## Mapping

| Element | File |
|---|---|
| Motor channels, encoder buses, module assignments, IMU bus and Invert heading, apply button | `station/views/mapping_tab.py` |

## Tuning

| Element | File |
|---|---|
| Tuning sliders, Load starting values, apply button | `station/views/tuning_tab.py` |

## Wiring

| Element | File |
|---|---|
| Page: wire color bar, rail colors, chassis plan, 40-pin header map, power, motor controller, encoder and IMU diagrams, rules, conductor schedule, after-wiring checklist, sources | `station/assets/wiring.html` |
| Tab, and the "Open the wiring diagram in your browser" fallback | `station/views/wiring_tab.py` |
| Embedded browser | `station/webpane.py` |
| Motor and wheel names, pin check against the robot | `station/wiring.py` |
| Header pins | `common/config.py` |
