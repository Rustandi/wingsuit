"""One conversation at a time: who has the screen, until when, and what the others get."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client as Pipe

import pytest

from wingsuit import callers, engine, link, win32
from wingsuit.lease import BARRED_S, IDLE_S, Barred, Busy, Caller, Leases, Process

SHELL, OTHER = (Process(11, 5), Process(1, 1)), (Process(12, 6), Process(2, 2))
A, B = Caller("a", "session", SHELL), Caller("b", "session", OTHER)
BAR = Caller("bar", trusted=True)


class Clocked(Leases):
    def __init__(self):
        self.now, self.ended, self.forgotten = 0.0, set(), []
        super().__init__(lambda p: p not in self.ended, lambda owner, why: self.forgotten.append(owner), lambda: self.now)

    def once(self, caller):
        lease = self.enter(caller)
        self.leave(lease)
        return lease


@pytest.fixture
def leases():
    return Clocked()


# ---- the lease by itself -----------------------------------------------------------------------------------------------------
def test_the_first_one_has_it_and_the_next_one_after_a_while(leases):
    first = leases.once(A)
    leases.now = IDLE_S
    with pytest.raises(Busy, match="a Freehand conversation uses it"):
        leases.enter(B)
    leases.once(A)  # which begins the wait anew
    leases.now += IDLE_S
    assert leases.once(A) is first
    leases.now += IDLE_S + 1
    assert leases.once(B).owner == "b"
    assert leases.forgotten == ["a"]
    assert first.over


def test_a_long_command_does_not_lose_it(leases):
    lease = leases.enter(A)
    leases.now = IDLE_S * 5
    leases.ended.add(SHELL[-1])
    with pytest.raises(Busy):
        leases.enter(B)
    leases.leave(lease)
    assert leases.once(B)


def test_the_wait_begins_when_a_command_ends(leases):
    lease = leases.enter(A)
    leases.now = IDLE_S * 5
    leases.leave(lease)
    leases.now += IDLE_S
    with pytest.raises(Busy):
        leases.enter(B)
    leases.now += 1
    assert leases.once(B)


def test_it_ends_with_the_program_that_had_it(leases):
    leases.once(A)
    leases.ended.add(SHELL[0])  # one shell for each command is how Freehand works
    with pytest.raises(Busy):
        leases.enter(B)
    leases.ended.add(SHELL[-1])
    assert leases.once(B)


def test_a_name_alone_proves_nothing(leases):
    leases.once(A)
    for lineage in ((), OTHER, (Process(1, 99),)):  # the last one: the number of an ended process, used again
        with pytest.raises(Busy, match="another program"):
            leases.enter(Caller("a", "session", lineage))
    assert leases.once(Caller("a", "session", (Process(13, 7), SHELL[-1])))


def test_nobody_gets_it_without_a_process(leases):
    with pytest.raises(Busy, match="did not tell"):
        leases.enter(Caller("a", "session"))
    assert leases.current() is None


def test_the_first_command_from_the_bar_settles_who_may_go_on(leases):
    leases.once(BAR)
    with pytest.raises(Busy):
        leases.enter(Caller("bar", "bar"))
    leases.once(Caller("bar", "bar", SHELL))
    with pytest.raises(Busy):
        leases.enter(Caller("bar", "bar", OTHER))
    assert leases.once(BAR)


def test_a_stopped_conversation_has_to_be_quiet_first(leases):
    lease = leases.enter(A)
    leases.stop()
    assert "pressed stop" in lease.over
    with pytest.raises(Barred):
        leases.enter(A)
    leases.once(B)  # somebody else may begin at once
    leases.release("b", "")
    leases.now += BARRED_S - 1
    with pytest.raises(Barred):  # it goes on trying
        leases.enter(A)
    leases.now += BARRED_S - 1
    with pytest.raises(Barred):
        leases.enter(A)
    leases.now += BARRED_S
    assert leases.once(A)
    leases.stop()
    leases.pardon()
    assert leases.once(A)


def test_the_bar_may_begin_again_right_after_a_stop(leases):
    leases.once(BAR)
    leases.once(Caller("bar", "bar", SHELL))
    leases.stop()
    leases.stop()
    assert leases.once(Caller("bar", "bar", SHELL))


def test_renewing_and_releasing_is_for_the_owner(leases):
    leases.once(A)
    leases.now = IDLE_S - 1
    leases.renew("b")
    leases.release("b", "")
    leases.renew("a")
    leases.now += IDLE_S
    lease = leases.enter(A)
    leases.release("a", "Done.")  # one of its commands is still under way
    assert not lease.over
    assert leases.current() is lease
    leases.leave(lease)
    leases.now += IDLE_S + 1
    leases.renew("a")  # too late
    assert leases.current() is None


# ---- on the screen -------------------------------------------------------------------------------------------------------------
@pytest.fixture
def form(desk):
    w = desk.window("Hush-title", "shop.exe")
    desk.focus = desk.add(w, "field", "Name")
    desk.add(w, "button", "Save")
    return w


@pytest.fixture(autouse=True)
def immortal(monkeypatch):
    """The invented processes."""
    real = callers.alive
    monkeypatch.setattr(callers, "alive", lambda p: p in (*SHELL, *OTHER) or real(p))


@pytest.mark.parametrize("command", [["look"], ["look", "--picture"], ["click", "Save"], ["type", "x"], ["key", "tab"],
                                     ["windows"], ["say", "Hello"], ["clear"], ["point", "Save"], ["wait", "0.1"],
                                     ["do", "click Save"], ["open", "Paint"], ["focus", "Hush-title"]], ids=" ".join)
def test_another_conversation_is_told_at_once_that_it_is_busy(rig, desk, form, command):
    rig("look", who=A)
    cleared = rig.stage.cleared
    start = time.monotonic()
    reply = rig(*command, who=B)
    assert time.monotonic() - start < 1
    assert (reply.ok, reply.reason, reply.picture) == (False, "busy", None)
    assert "Hush" not in reply.text
    assert not desk.log
    assert not rig.stage.marks
    assert not rig.stage.said
    assert rig.stage.cleared == cleared


def test_status_says_who_has_it_and_takes_nothing(rig, desk, form):
    assert "Nobody uses the screen" in rig("status", who=B).text
    assert rig("look", who=A).ok
    assert "You use the screen" in rig("status", who=A).text
    said = rig("status", who=B).text
    assert "busy: a Freehand conversation uses it" in said
    assert "Hush" not in said
    assert "Hush" not in rig("status", who=Caller("a", "session", OTHER)).text
    assert rig("click", "Save", who=A).ok


def test_whoever_lost_it_looks_again_and_old_numbers_mean_nothing_else(rig, desk, form):
    number = next(line.split()[0] for line in rig("look", "--picture", who=A).text.splitlines() if '"Save"' in line)
    rig.free()
    rig("look", who=B)
    rig.free()
    for command in (["click", number], ["click", "Save"], ["click", "50,50"], ["key", "enter"], ["type", "x"]):
        reply = rig(*command, who=A)
        assert not reply.ok
        assert "look" in reply.text
    assert not desk.log
    new = [line.split()[0] for line in rig("look", who=A).text.splitlines()[1:]]
    assert number not in new
    assert rig("click", "Save", who=A).ok


def test_it_remembers_only_so_many_conversations(rig, desk, form):
    for i in range(engine.CLIENTS + 9):
        rig("look", who=f"c{i}")
        rig.free()
    assert len(rig.engine.clients) <= engine.CLIENTS


def test_stop_ends_an_outside_conversation_also_after_a_new_message(rig, desk, form):
    rig("look", who=A)
    rig.engine.stop()
    assert "pressed stop" in rig("click", "Save", who=B).text
    rig.engine.resume()  # the person writes in the bar
    reply = rig("click", "Save", who=A)
    assert reply.reason == "stopped"
    assert rig("look", who="bar").ok
    assert not desk.log
    rig.engine.stop()
    rig.engine.resume(everyone=True)
    assert rig("look", who=A).ok


def test_a_command_that_waited_for_another_of_its_own_ends_with_the_lease(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "PERSON_LIMIT_S", 0.4)
    rig.stage.writing = True  # the person is busy for longer than it waits
    replies = []
    commands = [threading.Thread(target=lambda: replies.append(rig("click", "Save", who=A))) for _ in range(2)]
    for command in commands:
        command.start()
        time.sleep(0.1)
    commands[0].join(3)
    rig.stage.writing = False
    commands[1].join(3)
    assert sorted("Ask them whether to go on" in r.text for r in replies) == [False, True]
    assert not any(r.ok for r in replies)
    assert not desk.log
    assert rig("look", who=B).ok


# ---- real processes and pipes ----------------------------------------------------------------------------------------------------
@pytest.fixture
def served(rig, form, monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    server = link.Server(lambda request, gone: vars(rig.engine.run(
        request["argv"], callers.identify(request.get("session", ""), request["process"]), gone)))
    yield server
    server.close()


def test_windows_says_who_is_at_the_other_end(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    server = link.Server(lambda request, gone: {"process": request["process"]})
    assert link.call({"process": 4, "argv": []}) == {"process": os.getpid()}
    server.close()


def test_a_gone_client_leaves_nothing_behind(rig, desk, form, served):
    first = Pipe(link.address(), "AF_PIPE", authkey=link.key())
    first.send_bytes(json.dumps({"argv": ["do", "wait 20\nclick Save"], "session": "one"}).encode())
    end = time.monotonic() + 3
    while not rig.engine.running():
        assert time.monotonic() < end
        time.sleep(0.01)
    assert link.call({"argv": ["click", "Save"], "session": "two"})["reason"] == "busy"
    first.close()
    while rig.engine.leases.current():
        assert time.monotonic() < end
        time.sleep(0.01)
    assert link.call({"argv": ["look"], "session": "two"})["ok"]
    assert not desk.log  # neither the rest of the first nor the one that was refused
    assert rig.engine.clients["one"].lost


def test_commands_of_one_session_are_known_by_the_program_that_runs_them(rig, desk, form, served):
    def command(session, *argv):
        env = {**os.environ, "FREEHAND_SESSION": session}
        done = subprocess.run([sys.executable, "-m", "wingsuit.cli", *argv], env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=30, check=False)
        return done.returncode, done.stdout

    assert command("one", "look")[0] == 0
    assert command("one", "click", "Save")[0] == 0
    code, said = command("two", "click", "Save")
    assert code == 1
    assert "busy" in said
    assert len(desk.did("click")) == 1


def test_a_lineage_goes_up_to_a_host_and_not_through_a_reused_number(monkeypatch):
    table = {5: (4, "python.exe"), 4: (3, "bash.exe"), 3: (2, "agent.exe"), 2: (1, "Code.exe"), 1: (0, "x.exe")}
    born = {5: 50, 4: 40, 3: 30, 2: 20, 1: 10}
    monkeypatch.setattr(win32, "processes", lambda: table)
    monkeypatch.setattr(win32, "born", lambda pid: born.get(pid, 0))
    assert [p.pid for p in callers.lineage(5)] == [5, 4, 3]
    assert callers.identify("", 5).id == "terminal:3:30"
    born[4] = 60  # younger than its child
    assert [p.pid for p in callers.lineage(5)] == [5]
    assert callers.lineage(99) == ()


def test_a_process_that_ended_is_not_alive():
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    line = callers.lineage(child.pid)
    me = Process(os.getpid(), win32.born(os.getpid()))
    assert me in line
    assert callers.alive(line[0])
    child.communicate(b"\n", timeout=20)
    assert not callers.alive(line[0])  # although this test still holds on to it
    assert callers.alive(me)
    assert not callers.alive(me._replace(born=me.born - 1))  # an ended process, whose number this one got
