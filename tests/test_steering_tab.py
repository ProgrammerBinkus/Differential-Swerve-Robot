"""The Steering tab's graphs: angle folding, wrap splitting, and the history it keeps."""

from station.views.steering_tab import HISTORY_S, SteeringTab, mod360, split_on_wrap


def test_mod360_folds_angles_into_one_turn():
    assert mod360(-90.0) == 270.0
    assert mod360(180.0) == 180.0
    assert mod360(370.0) == 10.0


def test_split_on_wrap_breaks_lines_where_the_angle_crosses_0_360():
    points = [(0, 350.0), (1, 355.0), (2, 3.0), (3, 8.0)]       # turning up through 360 -> 0
    assert split_on_wrap(points) == [[(0, 350.0), (1, 355.0)], [(2, 3.0), (3, 8.0)]]
    assert split_on_wrap([(0, 10.0), (1, 100.0), (2, 190.0)]) == [[(0, 10.0), (1, 100.0), (2, 190.0)]]
    assert split_on_wrap([]) == []


def telemetry(angle, target, stale=False, fault=False):
    module = {"angle": angle, "target": target, "stale": stale, "fault": fault, "steer": 0.1}
    return {"modules": {"FL": module, "FR": module, "BL": module, "BR": module}}


def test_tab_keeps_recent_samples_and_draws_them(tk_root):
    now = [100.0]
    tab = SteeringTab(tk_root, clock=lambda: now[0])
    tab.add_telemetry(telemetry(-170.0, 170.0))
    now[0] += 0.05
    tab.add_telemetry(telemetry(-165.0, 170.0, stale=True))
    assert [s.angle for s in tab.samples("FL")] == [-170.0, -165.0]
    assert tab.samples("BR")[-1].stale
    tab.redraw()                                    # draws without errors, wrap and shading included
    now[0] += HISTORY_S + 1
    tab.add_telemetry(telemetry(0.0, None))
    assert len(tab.samples("FL")) == 1              # older than the history window: dropped
    tab.toggle_pause()
    assert tab.paused
    tab.clear()
    assert tab.samples("FL") == []
    tab.destroy()


def test_tab_ignores_telemetry_without_modules(tk_root):
    tab = SteeringTab(tk_root)
    tab.add_telemetry({"modules": None})
    tab.add_telemetry({})
    assert tab.samples("FL") == []
    tab.destroy()


def test_time_labels_spread_out_on_long_windows():
    from station.views.steering_tab import time_label_step
    assert time_label_step(5, 800) == 1
    assert time_label_step(30, 400) == 5         # 30 labels in 400 px would pile on top of each other
    assert time_label_step(30, 1800) == 1


def test_switching_the_window_moves_the_highlight(tk_root):
    tab = SteeringTab(tk_root)
    tab._set_window("30")
    assert tab.window_s == 30.0
    assert tab._window_switch.value == "30"
    tab.destroy()
