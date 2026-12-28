"""Which actions the person is asked about first.

This reads labels, so it is a seat belt and not a lock: a button with an unusual name gets through. The model is told
to ask with --confirm for anything else that cannot be undone, and the person can always press Esc twice.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from wingsuit.inputs import CTRL, ENTER, SHIFT

_STARTS = re.compile(
    r"(?:send|submit|post|publish|tweet|pay|buy|purchase|place (?:your )?order|order now|check ?out|book now|donate|"
    r"transfer|subscribe|unsubscribe|cancel (?:subscription|plan|order)|delete|remove|erase|discard|don.t save|"
    r"uninstall|install|overwrite|empty (?:the )?(?:trash|recycle bin|bin|folder)|format (?:disk|drive|this)|"
    r"factory reset|reset (?:this pc|password|all|everything)|sign out|log ?out|deactivate|shut ?down|restart|"
    r"run anyway|allow|grant|authori[sz]e|confirm|merge|deploy|"
    r"enviar|eliminar|borrar|excluir|apagar|pagar|comprar|publicar|envoyer|supprimer|payer|acheter|publier|"
    r"senden|löschen|bezahlen|kaufen|veröffentlichen|kirim|hapus|bayar|beli|terbitkan|invia|elimina|paga|acquista|"
    r"verzenden|verwijderen|betalen|kopen|отправить|удалить|купить|оплатить|إرسال|حذف|شراء|دفع)\b", re.IGNORECASE)
_ANYWHERE = re.compile(r"\bpermanently\b|\bforever\b|送信|削除|購入|支払|发送|删除|支付|购买|發送|刪除|보내기|전송|삭제|구매|결제",
                       re.IGNORECASE)
_GENERIC = re.compile(r"(?:yes|ok|okay|continue|proceed|next|i agree|sure|ya|oui|sí|ja|sim)\b", re.IGNORECASE)
_CONSEQUENCE = re.compile(r"delet|remov|eras|permanent|be undone|overwrit|replac|\bpay|purchas|will lose|discard|"
                          r"uninstall|hapus|elimin|supprim|lösch|borrar|excluir", re.IGNORECASE)
_CHAT_APPS = re.compile(r"whatsapp|telegram|signal|discord|slack|teams|messenger|skype|wechat|weixin|viber|\bline\b|"
                        r"google chat|instagram|messages", re.IGNORECASE)
_MAIL_AND_SOCIAL = re.compile(r"gmail|outlook|thunderbird|\bmail\b|linkedin|facebook|\bx\b|twitter|reddit|github", re.IGNORECASE)
_SEARCH = re.compile(r"search|find|jump|filter|cari|buscar|suche|recherch|zoek|address", re.IGNORECASE)
# What a label says that it does. The words are among those above; this only sorts them.
_KINDS = {
    "send": re.compile(r"(?:send|enviar|envoyer|senden|kirim|invia|verzenden|отправить|إرسال)\b|送信|发送|發送|보내기|전송",
                       re.IGNORECASE),
    "submit": re.compile(r"submit\b", re.IGNORECASE),
    "publish": re.compile(r"(?:post|publish|tweet|publicar|publier|veröffentlichen|terbitkan)\b", re.IGNORECASE),
    "pay": re.compile(r"(?:pay|buy|purchase|place (?:your )?order|order now|check ?out|book now|donate|transfer|pagar|"
                      r"comprar|payer|acheter|bezahlen|kaufen|bayar|beli|paga|acquista|betalen|kopen|купить|оплатить|"
                      r"شراء|دفع)\b|購入|支払|支付|购买|구매|결제", re.IGNORECASE),
    "delete": re.compile(r"(?:delete|remove|erase|discard|don.t save|empty|permanently|eliminar|borrar|excluir|apagar|"
                         r"supprimer|löschen|hapus|elimina|verwijderen|удалить|حذف)\b|削除|删除|刪除|삭제", re.IGNORECASE),
}
DELETE, SPACE = 0x2E, 0x20


def risky_label(name: str, around: Iterable[str] = ()) -> bool:
    """*around*: the other text of a small dialog, for a button that only says Yes or OK."""
    name = name.strip()
    if _STARTS.match(name) or (len(name) < 60 and _ANYWHERE.search(name)):
        return True
    return bool(_GENERIC.match(name) and any(_CONSEQUENCE.search(text) for text in around))


def generic(name: str) -> bool:
    """A button that only says Yes or OK, so that what it does is in the question."""
    return bool(_GENERIC.match(name.strip()))


def kind(label: str) -> str:
    """What sort of thing it says it does: a key of _KINDS, or "other"."""
    return next((name for name, words in _KINDS.items() if words.match(label.strip())), "other")


def consequence(name: str, around: Iterable[str]) -> str:
    """The text of a dialog that says what its Yes or OK would do."""
    return next((text for text in around if _CONSEQUENCE.search(text)), "") if _GENERIC.match(name.strip()) else ""


def dialog_kind(text: str) -> str:
    """The same as kind(), from the text of a dialog and not from its button."""
    if re.search(r"delet|remov|eras|permanent|discard|will lose|hapus|elimin|supprim|lösch|borrar|excluir", text,
                 re.IGNORECASE):
        return "delete"
    return "pay" if re.search(r"\bpay|purchas", text, re.IGNORECASE) else "other"


def is_chat(exe: str, title: str) -> bool:
    return bool(_CHAT_APPS.search(exe) or _CHAT_APPS.search(title))


def keys_send(keys: Sequence[int], exe: str, title: str, field: str) -> bool:
    """Whether this key press sends what was written: Enter in a chat, Ctrl+Enter in a chat, a mail or a post."""
    if _SEARCH.search(field):
        return False
    if list(keys) == [ENTER]:
        return is_chat(exe, title)
    return list(keys) == [CTRL, ENTER] and (is_chat(exe, title) or bool(_MAIL_AND_SOCIAL.search(f"{exe} {title}")))


def keys_kind(exe: str, title: str) -> str:
    """What such a key press does there: a message has somebody who gets it, a post does not."""
    mail = re.search(r"mail|outlook|thunderbird", f"{exe} {title}", re.IGNORECASE)
    return "send" if mail or is_chat(exe, title) else "publish"


def keys_press(keys: Sequence[int], role: str) -> bool:
    """Whether this key does what a click on the control that has the keyboard would do."""
    return list(keys) in ([ENTER], [SPACE]) and role in ("button", "link", "menu item")


def keys_delete(keys: Sequence[int], exe: str) -> bool:
    return exe.lower() == "explorer.exe" and list(keys) in ([DELETE], [SHIFT, DELETE])
