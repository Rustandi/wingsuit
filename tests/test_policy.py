"""What may be seen and done, for each scope, with invented secrets that must never come out."""

from __future__ import annotations

import io
import json
import threading
import time

import pytest
from conftest import SCREEN, SHOT, TAKE
from PIL import Image

from wingsuit import capture, config, win32
from wingsuit.policy import Policy
from wingsuit.win32 import Rect

RED, GREEN, BLUE, GREY = (255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 128, 128)
PICTURES = (["look", "--picture"], ["look", "--marks"])
READS = (["look"], ["look", "--all"], ["read"], ["find", "a"], ["windows"], ["wait", "0.01"])
ACTS = (["click", "Save"], ["click", "Save", "--quiet"], ["hover", "Save"], ["type", "x"], ["key", "tab"],
        ["scroll", "down"], ["focus", "Letter"], ["point", "Save"])


@pytest.fixture
def form(desk):
    w = desk.window("Letter", "editor.exe")
    desk.add(w, "field", "Name", value="Ana")
    desk.add(w, "button", "Save")
    return w


@pytest.fixture
def vault(desk, form):
    w = desk.window("Hush-title - Bitwarden", "Bitwarden.exe", Rect(500, 300, 600, 500))
    desk.add(w, "field", "Hush-name", value="Hush-value")
    desk.add(w, "button", "Save")
    return w


@pytest.fixture
def seen(desk, monkeypatch):
    """Real pictures of the make-believe desktop, on which each window has one colour."""
    colors = {}

    def grab(rect):
        image = Image.new("RGB", (SCREEN.w, SCREEN.h), GREY)
        for w in reversed(desk.stack):
            image.paste(colors.get(w.hwnd, GREY), (w.rect.x, w.rect.y, w.rect.right, w.rect.bottom))
        return image.crop((rect.x, rect.y, rect.right, rect.bottom))

    monkeypatch.setattr(capture, "take", TAKE)
    monkeypatch.setattr(capture, "shot", SHOT)
    monkeypatch.setattr(capture, "grab", grab)

    def look(rig, *argv):
        reply = rig(*argv)
        assert reply.picture, reply.text
        image = Image.open(io.BytesIO(reply.picture.data)).convert("RGB")
        at = reply.picture.rect
        return lambda x, y: tuple(255 if v > 200 else 0 if v < 55 else 128
                                  for v in image.getpixel(((x - at.x) * image.width // at.w,
                                                           (y - at.y) * image.height // at.h)))

    look.colors = colors
    return look


# ---- the policy by itself --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("scope", "sees", "window", "display"), [
    ("none", False, False, False), ("controls", True, False, False), ("window", True, True, False),
    ("display", True, True, True), ("everything", False, False, False), (None, False, False, False),
    ([], False, False, False)])
def test_what_each_scope_allows(scope, sees, window, display):
    p = Policy.of({"scope": scope, "mode": "ask", "private": []})
    assert (p.sees, p.pictures(), p.pictures(display=True)) == (sees, window, display)
    assert bool(p.against_seeing()) is not sees
    assert bool(p.against_picture(display=True)) is not display
    assert bool(p.against_acting()) is not sees


def test_damaged_settings_allow_the_least():
    p = Policy.of({})
    assert not p.sees
    assert p.mode == "show"
    assert Policy.of({"private": [3, "", " ", "KeePass"]}).private == ("keepass",)
    assert Policy.of({"private": ["KeePass"]}).hides("", "KEEPASSXC.exe")
    assert not Policy.of({"private": ["KeePass"]}).hides("Letter", "editor.exe")


@pytest.mark.parametrize(("saved", "scope", "chosen"), [
    ('{"picture": false}', "controls", False), ('{"picture": true}', "window", False), ("{", "controls", False),
    (None, "window", False), ("{}", "window", False), ('{"picture": "no"}', "controls", False), ("[]", "controls", False),
    ('{"scope": "everything"}', "controls", False), ('{"scope": 1}', "controls", False),
    ('{"scope": "window"}', "window", True), ('{"scope": "none", "picture": true}', "none", True)])
def test_pictures_are_on_unless_turned_off_or_unclear(monkeypatch, tmp_path, saved, scope, chosen):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    if saved is not None:
        (tmp_path / "config.json").write_text(saved, encoding="utf-8")
    assert config.load()["scope"] == scope
    assert config.scope_chosen() is chosen


def test_the_private_list_survives(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    file = tmp_path / "config.json"
    file.write_text('{"private": ["Diary"], "picture": true}', encoding="utf-8")
    assert config.load()["private"] == ["Diary"]
    file.write_text('{"private": ["Diary", 7]}', encoding="utf-8")
    assert config.load()["private"] == ["Diary", *config.DEFAULTS["private"]]


@pytest.mark.parametrize("scope", config.SCOPES)
def test_an_older_version_does_not_send_pictures_either(monkeypatch, tmp_path, scope):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    config.save({**config.DEFAULTS, "scope": scope})
    assert json.loads((tmp_path / "config.json").read_text())["picture"] is (scope in ("window", "display"))


# ---- command by scope by window --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("scope", config.SCOPES)
@pytest.mark.parametrize("command", [*READS, *PICTURES, ["look", "--screen"], *ACTS], ids=" ".join)
def test_an_ordinary_window(rig, desk, form, scope, command):
    rig.settings["scope"] = scope
    allowed = (scope != "none" and (command not in PICTURES or scope in ("window", "display"))
               and ("--screen" not in command or scope == "display"))
    reply = rig(*command)
    assert reply.ok is allowed, reply.text
    if not allowed:
        assert "Only they can change this" in reply.text
        assert not desk.log
        assert not desk.pictures
        assert not rig.stage.marks
        assert "Ana" not in reply.text or scope != "none"


@pytest.mark.parametrize("scope", config.SCOPES)
@pytest.mark.parametrize("command", [*READS, *PICTURES, *ACTS, ["status"], ["focus", "Bitwarden"], ["open", "Bitwarden"],
                                     ["do", "look\nclick Save"]], ids=" ".join)
def test_a_private_window_in_front(rig, desk, vault, scope, command):
    rig.settings["scope"] = scope
    reply = rig(*command)
    assert "Hush" not in reply.text
    if command != ["focus", "Letter"]:
        assert not desk.log
        assert not desk.pictures
        assert not rig.stage.marks
        assert desk.stack[0] is vault
    assert "Hush" not in str(rig.stage.asked)


def test_nothing_shared_still_leaves_words(rig, desk, form):
    rig.settings["scope"] = "none"
    assert rig("say", "Hello").ok
    assert rig("clear").ok
    status = rig("status").text
    assert "nothing of the screen" in status
    assert "Letter" not in status
    failed = rig("do", "say Hello\nlook")
    assert not failed.ok
    assert "Step 2 failed" in failed.text  # and what was done before it is still told
    assert "Save" not in failed.text


def test_a_password_is_never_read(rig, desk, form):
    desk.add(form, "field", "Password", password=True, value="Hush-value")
    for command in (["look"], ["read"], ["read", "Password"], ["find", "Hush-v"], ["wait", "0.3", "--for", "Hush-v"]):
        assert "Hush-value" not in rig(*command).text
    assert not rig("find", "Hush-v").ok


# ---- private things that are part of, or on top of, something else -----------------------------------------------------------
def test_a_private_popup_of_an_ordinary_app(rig, desk, form, monkeypatch):
    popup = desk.window("Bitwarden", "editor.exe", Rect(150, 150, 300, 300), pid=form.pid, owner=form.hwnd)
    desk.popups.add(popup.hwnd)
    desk.add(popup, "button", "Hush-name")
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    assert "Hush" not in rig("look").text
    assert rig("look", "--picture").picture
    assert "private" in rig("click", "100,100").text
    assert "private" in rig("point", "100,100").text
    assert not rig.stage.marks
    assert not desk.did("click")


def test_a_private_popup_with_a_button_of_the_same_name(rig, desk, form, monkeypatch):
    save = next(c for c in desk.controls[form.hwnd] if c.name == "Save")
    popup = desk.window("Bitwarden", "editor.exe", Rect(100, 100, 300, 300), pid=form.pid, owner=form.hwnd)
    desk.popups.add(popup.hwnd)
    desk.add(popup, "button", "Save", rect=save.rect)
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    assert "covered by a private window" in rig("click", "Save").text
    assert not desk.did("click")


def test_an_untitled_menu_of_a_private_window_is_private(rig, desk, vault):
    menu = desk.window("", "host.exe", Rect(0, 0, 90, 90), owner=vault.hwnd)
    assert rig.engine.is_private(menu)


def test_nothing_is_dragged_onto_a_private_window(rig, desk, form):
    rig("look", "--screen")
    target = desk.add(form, "item", "Bin", rect=Rect(700, 500, 50, 50))
    desk.window("Bitwarden", "Bitwarden.exe", Rect(650, 450, 200, 200))
    rig.engine.last_front = form.hwnd
    rig.engine.note_front = lambda: None
    assert "private" in rig("drag", "Save", "Bin").text
    assert not desk.did("drag")
    assert target


# ---- pictures --------------------------------------------------------------------------------------------------------------
def test_a_picture_of_a_window_shows_no_other(rig, desk, form, seen, monkeypatch):
    other = desk.window("Mail", "mail.exe", Rect(500, 300, 200, 200))
    menu = desk.window("", "editor.exe", Rect(850, 400, 200, 100), pid=form.pid)
    seen.colors.update({form.hwnd: GREEN, other.hwnd: RED, menu.hwnd: BLUE})
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    at = seen(rig, "look", "--picture")
    assert at(300, 200) == GREEN
    assert at(600, 400) == (0, 0, 0)  # another app in front of it
    assert at(1000, 450) == BLUE  # its own menu, which reaches beyond it
    assert at(1000, 200) == (0, 0, 0)  # the desktop beside it


def test_a_private_window_is_black_where_it_can_be_seen(rig, desk, form, vault, seen):
    seen.colors.update({form.hwnd: GREEN, vault.hwnd: RED})
    desk.raise_(form.hwnd)
    at = seen(rig, "look", "--screen")
    assert at(600, 400) == GREEN  # it is behind this
    assert at(1050, 500) == (0, 0, 0)
    assert at(1500, 900) == GREY
    desk.glass.add(form.hwnd)
    assert seen(rig, "look", "--screen")(600, 400) == (0, 0, 0)
    assert seen(rig, "look", "--picture")(600, 400) == (0, 0, 0)


def test_an_overlay_to_look_through_does_not_blacken_the_picture(rig, desk, form, seen, monkeypatch):
    seen.colors[form.hwnd] = GREEN
    ghost = desk.window("Overlay", "overlay.exe", SCREEN)
    seen.colors[ghost.hwnd] = GREEN  # it draws nothing, so the window shows
    desk.ghosts.add(ghost.hwnd)
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    assert seen(rig, "look", "--picture")(300, 200) == GREEN


@pytest.mark.parametrize("how", ["--picture", "--screen"])
def test_password_fields_are_black_in_every_window_and_in_a_zoom(rig, desk, form, seen, how):
    behind = desk.window("Shop", "shop.exe", Rect(1000, 100, 500, 500))
    desk.raise_(form.hwnd)
    seen.colors.update({form.hwnd: GREEN, behind.hwnd: BLUE})
    desk.add(form, "field", "Password", password=True, rect=Rect(200, 300, 200, 60))
    desk.add(behind, "field", "Password", password=True, rect=Rect(1100, 300, 200, 60))
    at = seen(rig, "look", how)
    assert at(300, 330) == (0, 0, 0)
    assert at(300, 450) == GREEN
    if how == "--screen":
        assert at(1200, 330) == (0, 0, 0)
    else:
        assert seen(rig, "look", "--zoom", "50,150,300,200")(300, 330) == (0, 0, 0)


def test_a_window_that_does_not_tell_its_password_fields(rig, desk, form, seen):
    other = desk.window("Shop", "shop.exe", Rect(1000, 100, 500, 500))
    desk.raise_(form.hwnd)
    seen.colors.update({form.hwnd: GREEN, other.hwnd: RED})
    desk.mute.add(other.hwnd)
    assert seen(rig, "look", "--screen")(1200, 300) == (0, 0, 0)
    desk.mute.add(form.hwnd)
    reply = rig("look", "--picture")
    assert not reply.ok
    assert reply.picture is None


def test_no_picture_while_windows_keep_moving(rig, desk, form, monkeypatch):
    take, x = capture.take, [500]
    other = desk.window("Mail", "mail.exe", Rect(500, 300, 200, 200))
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)

    def slow(*args, **more):
        x[0] += 10
        i = next(i for i, w in enumerate(desk.stack) if w.hwnd == other.hwnd)
        desk.stack[i] = win32.Window(other.hwnd, "Mail", "App", other.pid, "mail.exe", Rect(x[0], 300, 200, 200), False)
        return take(*args, **more)

    monkeypatch.setattr(capture, "take", slow)
    reply = rig("look", "--picture")
    assert not reply.ok
    assert reply.picture is None


# ---- changes in the middle of a task ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("told", [True, False])
def test_less_scope_revokes_the_picture(rig, desk, form, told):
    rig("look", "--picture")
    rig.settings["scope"] = "controls"
    if told:
        rig.engine.settings_changed()
        assert rig.engine.clients["a"].seen is None
    for command in (["click", "300,200"], ["look", "--zoom", "10,10,50,50"], ["point", "300,200"]):
        assert "not pictures" in rig(*command).text
    assert rig.engine.clients["a"].seen is None
    assert not desk.log
    rig.settings["scope"] = "window"
    assert not rig("click", "300,200").ok  # more scope does not bring it back
    assert rig("click", "Save").ok


def test_a_picture_of_the_screen_is_revoked_when_only_the_window_is_shared(rig, desk, form):
    rig("look", "--screen")
    rig.settings["scope"] = "window"
    assert "active window only" in rig("click", "300,200").text
    assert not desk.log


@pytest.mark.parametrize("told", [True, False])
def test_an_app_that_becomes_private_cannot_be_used_by_number(rig, desk, form, told):
    number = next(line.split()[0] for line in rig("look").text.splitlines() if "Save" in line)
    rig.settings["private"] = ["Letter"]
    if told:
        rig.engine.settings_changed()
        assert not rig.engine.clients["a"].controls
    reply = rig("click", number)
    assert not reply.ok
    assert "Save" not in reply.text
    assert not desk.log


def test_an_app_behind_that_becomes_private_cannot_be_read_by_number(rig, desk, form):
    number = next(line.split()[0] for line in rig("look").text.splitlines() if "Name" in line)
    desk.window("Mail", "mail.exe")
    assert "Ana" in rig("read", number).text
    rig.settings["private"] = ["Letter"]
    reply = rig("read", number)
    assert not reply.ok
    assert "Ana" not in reply.text


@pytest.mark.parametrize("change", [{"scope": "none"}, {"private": ["Letter"]}])
def test_a_drawing_goes_when_its_window_may_not_be_seen(rig, desk, form, change):
    rig("point", "Save")
    mark = rig.stage.marks[-1]
    assert rig.engine.where(mark)
    rig.settings.update(change)
    assert rig.engine.where(mark) is None


@pytest.mark.parametrize("change", [{"scope": "none"}, {"mode": "show"}])
def test_a_change_in_the_middle_of_typing_counts(rig, desk, form, change):
    desk.focus = desk.controls[form.hwnd][0]
    rig.hands.before_char = lambda n: rig.settings.update(change) if n == 4 else None
    assert not rig("type", "Rustandi").ok
    assert desk.typed == "Rust"


@pytest.mark.parametrize("change", [{"scope": "none"}, {"mode": "show"}])
@pytest.mark.parametrize("quiet", [[], ["--quiet"]])
def test_a_change_during_the_question_counts(rig, desk, form, change, quiet):
    def ask(review, halted):
        rig.settings.update(change)
        return "yes"

    rig.stage.ask = ask
    assert not rig("click", "Save", *quiet, "--confirm", "Save it").ok
    assert not desk.log


def test_a_picture_is_not_handed_over_after_a_change(rig, desk, form, monkeypatch):
    take = capture.take

    def slow(*args, **more):
        rig.settings["scope"] = "controls"
        return take(*args, **more)

    monkeypatch.setattr(capture, "take", slow)
    for command in (["look", "--picture"], ["do", "look --picture"]):
        rig.settings["scope"] = "window"
        reply = rig(*command)
        assert not reply.ok
        assert reply.picture is None


# ---- only showing ------------------------------------------------------------------------------------------------------------
def test_only_showing_changes_nothing_in_the_app(rig, desk, form):
    rig.settings["mode"] = "show"
    far = desk.add(form, "button", "Far", offscreen=True, value="Far-text")
    for command in (["point", "Far"], ["circle", "Far"], ["arrow", "Save", "Far"], ["write", "Far", "here"]):
        assert "Ask the person to scroll" in rig(*command).text
    assert far.offscreen
    assert rig("read", "Far").ok
    assert far.offscreen
    rig("look")
    number = str(next(n for n, c in rig.engine.clients["a"].controls.items() if c.name == "Save"))
    cover = desk.window("Mail", "mail.exe", form.rect)
    assert "covered" in rig("point", number).text
    assert desk.stack[0] is cover
    assert not rig.stage.marks
    assert not desk.log


def test_waiting_for_a_click_ends_when_nothing_is_shared(rig, desk, form):
    replies = []
    waiting = threading.Thread(target=lambda: replies.append(rig("point", "Save", "here", "--wait", "5")))
    waiting.start()
    time.sleep(0.2)
    rig.settings["scope"] = "none"
    waiting.join(2)
    assert replies
    assert not replies[0].ok
