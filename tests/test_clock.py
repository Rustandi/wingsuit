"""Where the time went: durations only, each counted once."""

from __future__ import annotations

from wingsuit.clock import Clock


def test_an_inner_stage_is_not_counted_twice():
    now = [0.0]
    clock = Clock(lambda: now[0])

    def pass_(seconds):
        now[0] += seconds

    with clock.command("click"):
        pass_(1)
        with clock.stage("find"):
            pass_(2)
            with clock.stage("list"):
                pass_(4)
            pass_(2)
        with clock.command("a step inside it"), clock.stage("rest"):
            pass_(8)
    assert clock.rows[0] == ("click", {"list": 4, "find": 4, "rest": 8, "other": 1}) and len(clock.rows) == 1
    assert "17000" in clock.table()


def test_it_keeps_going_after_a_failure_and_outside_of_a_command():
    clock = Clock()
    with clock.stage("list"):
        pass
    assert "No command" in clock.table()
    for _ in range(2):
        try:
            with clock.command("click"), clock.stage("find"):
                raise ValueError
        except ValueError:
            pass
    assert len(clock.rows) == 2


def test_status_tells_the_times_and_nothing_that_was_done(rig, desk):
    desk.window("Secret plans", "editor.exe")
    rig("look")
    text = rig("status", "--times").text
    assert "latest 1 commands" in text and "listing what is there" in text and "Secret" not in text
