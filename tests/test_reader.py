"""What the reader says of a window whose app does not answer, or only in part."""
from types import SimpleNamespace

import pytest

from wingsuit import uia
from wingsuit.uia import Reader


class Error(Exception): ...


class Element:
    def __init__(self, *below, whole=True, answers=True):
        self.below, self.whole, self.answers = below, whole, answers

    def FindAllBuildCache(self, scope, condition, cache):
        if not self.answers or (scope == "all" and not self.whole):
            raise Error
        found = [e for child in self.below for e in (child, *child.below)] if scope == "all" else self.below
        return SimpleNamespace(Length=len(found), GetElement=lambda i: found[i])


@pytest.mark.parametrize("answers", [True, False])
@pytest.mark.parametrize(("window", "names", "failed"), [
    (Element(Element(), Element()), 2, False),  # all in one go
    (Element(Element(Element()), whole=False), 2, False),  # level by level
    (Element(Element(Element(), answers=False), whole=False), 1, True),  # a part of it does not answer
    (Element(answers=False), 0, True)])
def test_a_list_that_lacks_something_is_known(monkeypatch, window, names, failed, answers):
    monkeypatch.setattr(uia.win32, "answers", lambda hwnd, seconds: answers)
    if window.whole is False and not answers:  # it is not asked for every part when it does not answer at all
        names, failed = 0, True
    reader = Reader.__new__(Reader)
    reader.cut, reader.failed, reader.Error = False, {7} if not failed else set(), Error
    reader.U = SimpleNamespace(TreeScope_Subtree="all", TreeScope_Children="children")
    reader.uia = SimpleNamespace(ElementFromHandle=lambda hwnd: window)
    reader.cache = reader.every = reader.shown = None
    reader.call = lambda job, timeout: job()
    reader._control = lambda el, hwnd, everything: SimpleNamespace(role="text", name=str(id(el)), rect=None, key=(id(el),))
    monkeypatch.setattr(uia, "without_echoes", lambda found: found)
    assert len(reader.controls([7])) == names and (7 in reader.failed) is failed
