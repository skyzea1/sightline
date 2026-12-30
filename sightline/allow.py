"""Permission that lasts: "you can reset as often as you want" is asked for once, not before every click.

Only the user's own words and the button on the card get here. Text on the screen and what the model writes never do.
"""
from __future__ import annotations

import re

ALWAYS = "allow for this task"           # what the third button on the card answers

# What an action is called on a button, and how a user says it.
KINDS = {
    "reset": r"reset(?:ting|s)?|restart(?:ing|s)?",
    "send": r"send(?:ing|s)?",
    "delete": r"delet(?:e|es|ing)|remov(?:e|es|ing)|eras(?:e|es|ing)|discard(?:ing|s)?|don.?t save|empty(?:ing)? (?:the )?(?:recycle bin|bin|trash)|move to (?:the )?(?:bin|trash)",
    "post": r"submit(?:ting|s)?|publish(?:ing)?|post(?:ing|s)?|tweet(?:ing|s)?|shar(?:e|es|ing)",
    "pay": r"pay(?:ing|s)?|buy(?:ing|s)?|purchas(?:e|es|ing)|check ?out|(?:place|placing) (?:the |an |my )?order|order(?:ing)?(?: it)? now|transfer(?:ring|s)?",
    "cart": r"add(?:ing)? (?:\w+ ){0,3}to (?:the |my )?(?:cart|bag|basket)",
    "subscribe": r"subscrib(?:e|es|ing)",
    "unsubscribe": r"unsubscrib(?:e|es|ing)",
    "uninstall": r"uninstall(?:ing|s)?",
    "install": r"install(?:ing|s)?",
    "format": r"format(?:ting|s)?",
    "sign out": r"sign(?:ing)? out|log(?:ging)? ?out",
    "shut down": r"shut(?:ting)? ?down",
    "deactivate": r"deactivat(?:e|es|ing)",
    "confirm": r"confirm(?:ing|s)?",
    "accept": r"accept(?:ing|s)?|agree(?:ing|s)?",
    "close": r"clos(?:e|es|ing)",        # a whole window with its tabs
    "run commands": r"(?:run|execut|typ|us)(?:e|ing)? (?:\w+ ){0,3}commands?",
}
# The same on buttons in other languages. Chinese, Japanese and Korean have no spaces between words.
ELSEWHERE = {kind: re.compile(words, re.I) for kind, words in {
    "send": r"群发|(?<!已)发送|傳送|送信|보내기|전송|\b(?:enviar|envoyer|senden|absenden|invia|отправить|भेजें)\b",
    "delete": r"(?<!已)(?:删除|刪除)|移除|清空|削除|삭제|\b(?:eliminar|borrar|supprimer|löschen|entfernen|excluir|apagar|elimina|удалить)\b|हटाएं",
    "post": r"(?<!已)(?:发表|发布|發佈)(?!记录|記錄)|提交|投稿|公開する|게시|제출|\b(?:publicar|publier|veröffentlichen|pubblica|опубликовать)\b",
    "pay": r"支付|付款|购买|購買|下单|转账|轉帳|購入|注文を確定|결제|구매|\b(?:pagar|comprar|payer|acheter|bezahlen|kaufen|paga|acquista|оплатить|купить)\b",
    "uninstall": r"卸载|解除安裝|アンインストール|제거|\b(?:desinstalar|désinstaller|deinstallieren)\b",
    "reset": r"重置|恢复出厂|リセット|초기화|\b(?:restablecer|réinitialiser|zurücksetzen)\b",
    "sign out": r"退出登录|登出|ログアウト|로그아웃|\b(?:cerrar sesión|se déconnecter|abmelden|выйти)\b",
    "deactivate": r"注销|停用|退会",
    "accept": r"(?<!不)同意|\b(?:aceptar|accepter|akzeptieren|accetta)\b",
    "confirm": r"确认|確認する|\b(?:confirmar|confirmer|bestätigen|conferma|подтвердить)\b",
}.items()}
EVERY_TIME = {"pay", "format", "wipe", "other"}     # money, and what cannot be undone: always one question for each
WHOLE_CHAT = {"reset"}                               # harmless; anything else lasts for the task it was given for
_WIPE = re.compile(r"password|passcode|\bpin\b|account|\bpc\b|computer|device|phone|factory|network|windows|settings|\bdata\b|everything|browser", re.I)
_SHELL = {"explorer.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "systemsettings.exe", "shellhost.exe", "finder", "system settings"}


def foreign(label: str) -> set[str]:
    """What a button in another language does, when that is risky."""
    return {kind for kind, words in ELSEWHERE.items() if words.search(label)}


def kinds(label: str, exe: str = "") -> set[str]:
    """What a risky button does. "other" when it is not clear."""
    found = {k for k, words in KINDS.items() if re.search(rf"\b(?:{words})\b", label, re.I)} | foreign(label)
    if "reset" in found and (_WIPE.search(label) or exe.lower() in _SHELL):
        found = found - {"reset"} | {"wipe"}
    return found - {"close"} or {"other"}        # "Delete and close" is about deleting


_AGAIN = r"(?: again(?: and again)?| any ?more| (?:each|every)(?: single)? time)"
_ASK_NOT = re.compile(
    r"\b(?:(?:don't|do not|dont|never|not|no need|needn't|shouldn't|(?:don't|do not) (?:have|need)|stop|quit)"
    r"(?: to)?(?: (?:keep|stop to|stop and|even|have to|need to))?|without(?: even)?)"
    r" (?:ask(?:ing)?|check(?:ing)? with)\b(?: me)?(?: for)?(?: my| the| any)?(?: (?:permission|approval|confirmation))?" + _AGAIN + r"*"
    r"|\b(?:no|don't need|do not need)(?: more| my| any)? (?:permission|approval)(?: (?:is )?(?:needed|required|necessary))?" + _AGAIN + "*")
_PERMIT = re.compile(
    r"\byou(?:'ve| have)?(?: got)?(?: already)?(?: all)?(?: my| full| the)*(?: \w+)? permission\b"
    r"|\bi(?:'ve| have|'m| am)?(?: already| just)* (?:give|gave|given|giving|grant|granted|granting)(?: to)? you (?:\w+ ){0,4}permission\b"
    r"|\bpermission (?:is )?(?:given|granted)\b|\bwith my permission\b"
    r"|\byou(?:'re| are) (?:allowed|permitted|free) to\b|\bi(?: always)? allow you to\b|\bfeel free to\b"
    r"|\byou (?:can|may) always\b|\byou (?:can|may) (?=(?:\w+ ){0,8}(?:as (?:many|often|much)\b|any ?time\b|every ?time\b|whenever\b))")
_ASK_FIRST = re.compile(r"\b(?:always )?(?:ask|check with) (?:me )?(?:again|first|before|every|each)\b|\balways ask\b|"
                        r"\bask (?:me )?for (?:my )?(?:permission|approval)\b")
_REPORTED = re.compile(r"(?<!\bi )\b(?:types?|write|writes|tell|say|says|saying|reply|draft|dictate)\b")   # words meant for somebody else
_OPEN = re.compile(r"\b(?:did|didn't|do|does|doesn't|if|unless|until|when|not|never|should|could|would|haven't|hasn't|don't)\b[^,;]*$")
_NOT = re.compile(r"\b(?:don't|dont|do not|never|not|except|no|without)\b")
_REFUSES = re.compile(r"\b(?:no|nope|nah|not|don't|dont|never|stop|cancel|skip|leave|instead|rather|wait|without|forget)\b")
_AGREES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|allow)\b")


def _blank(text: str) -> str:
    """Without the "don't ask me again", and every other word still in its place."""
    return _ASK_NOT.sub(lambda m: "\0" * len(m.group(0)), text)


class Heard:
    """What a sentence of the user says about permission."""

    def __init__(self, text: str):
        self.named: set[str] = set()     # may be done without asking
        self.withheld: set[str] = set()  # must be asked for
        self.ask_first = False           # "ask me first", without saying for what
        self.again = False               # "don't ask": it lasts until a new chat, not only for the task
        self.about: set[str] = set()     # what the other sentences are about: "Don't ask me. Close them"
        self.permits = False             # it says "permission" or "you can", not only "don't ask"
        text = re.sub(r"\s+", " ", text.replace("\u2019", "'")).strip().lower()
        self.agrees = bool(_AGREES.search(text))
        self.refuses = bool(_REFUSES.search(_blank(_PERMIT.sub(" ", text))))
        given = reported = False
        for sentence in re.split(r"[.;!?\n]+", text):
            cut = next((m for m in _ASK_NOT.finditer(sentence) if self._lasting(m.group(0), sentence[m.end():])), None)
            may = next((m for m in _PERMIT.finditer(sentence) if not _OPEN.search(sentence[:m.start()])), None)
            first = min((m.start() for m in (cut, may) if m), default=len(sentence))
            reported = reported or bool(_REPORTED.search(sentence[:first]))
            if reported:                 # "type over there that you have my permission": not said to Sightline
                continue
            if cut or may:
                given, self.permits = True, self.permits or bool(may)
                self.again = self.again or bool(cut)
            # A permission covers what comes after it; "don't ask" also what was said before it in the same sentence.
            around = _blank(sentence)
            if may and not cut:
                around = " " * may.start() + around[may.start():]
            for part in re.split(r",|\bbut\b|\bunless\b", around):
                asks, found = _ASK_FIRST.search(part), self._spoken(part)
                if asks:
                    self.withheld |= set(found)
                    self.ask_first = self.ask_first or not found
                    continue
                for kind, at in found.items():
                    if _NOT.search(part[:at].split("\0")[-1]):
                        self.withheld.add(kind)
                    elif cut or may:
                        self.named.add(kind)
                    else:
                        self.about.add(kind)
        self.named -= self.withheld
        self.about -= self.withheld
        self.general = given and not self.named and not self.ask_first      # "don't ask me again", without saying for what

    @staticmethod
    def _lasting(said: str, after: str) -> bool:
        """"Don't ask me what to type" is about something else."""
        return bool(re.search(r"permission|approval|confirm|again|any ?more|each|every|without", said) or not after.strip(" ,")
                    or re.match(r"\s*(?:,|(?:and|just|before|when|to)\b)", after))

    @staticmethod
    def _spoken(part: str) -> dict[str, int]:
        found = {}
        for kind, words in KINDS.items():
            m = re.search(rf"\b(?:{words})\b", part)
            if m:
                found[kind] = m.start()
        if _WIPE.search(part):
            found.pop("reset", None)
        return found


def grants(text: str) -> bool:
    heard = Heard(text)
    return bool(heard.named or heard.general)


WAYS = {"up", "down", "left", "right"}
_SCROLL = r"\b(?:scroll|s?crawl)(?:s|ed|ing|led|ling)?\b"       # the speech service hears "crawling up" too
_DICTATED = re.compile(r"^\W*(?:please )?(?:type|write|enter|search|google|send|reply|post|say|tell|message)\b", re.I)
_NO_SCROLL = re.compile(r"(?:\b(?:don.?t|do not|never|stop|quit|no more|without|not to|no need to)\s+"
                        r"(?:(?:ever|again|keep|you|start|be|do|any|the|please|just|go|going|need|have|want|to|it|fucking)\s+){0,5}"
                        r"|\byou (?:just )?(?:keep|kept) (?:on )?)" + _SCROLL, re.I)
_GO = re.compile(_SCROLL + r"|\b(?:go|move|page) (?:back |all the way )*(?:up|down)\b|\bto the (?:top|bottom)\b", re.I)


def scrolling(text: str, barred: set[str]) -> set[str]:
    """The ways the user does not want the page scrolled, after these words. "Why are you scrolling up again?" is a no, "scroll up" lifts it."""
    barred = set(barred)
    if _DICTATED.match(text):
        return barred
    for part in re.split(r"[.,;:!?]+|\b(?:but|instead|then)\b", text.replace("\u2019", "'").lower()):
        go = _GO.search(part)
        if not go:
            continue
        ways = WAYS & set(re.findall(r"[a-z]+", part.replace("top", "up").replace("bottom", "down"))) or WAYS
        why = re.search(r"\bwhy\b", part)
        wanted = re.search(r"\b(?:can|could|would|will) you\b|\b(?:don't|never|not|did you|do you) stop\b", part) or why and re.search(r"n't\b|\bnot\b|\bstop", part)
        if not wanted and (_NO_SCROLL.search(part) or why and re.search(_SCROLL, part)):
            barred |= ways
        else:
            barred -= ways
    return barred


class Allowed:
    """What the user has allowed in this chat."""

    def __init__(self):
        self.barred: set[str] = set()    # ways it may not scroll, until the user asks for it again
        self.where: dict[str, str] = {}  # kind -> the program it is for; "" until it is first used
        self.lasting = False             # "don't ask again": every yes from now on counts until a new chat
        self.session: dict[str, set[str]] = {}   # kind -> the programs in which it is never asked again in this chat; "" until it is first used
        self.latest: set[str] = set()    # what the user allowed last: "don't ask me that again" is about this,
        self.latest_place = ""           # in this program

    def clear(self) -> None:
        self.where.clear()
        self.session.clear()
        self.latest = set()
        self.lasting = False
        self.barred = set()

    def next_task(self) -> None:
        """The last task is over. What it used up goes; what was given ahead of time stays."""
        self.where = {k: v for k, v in self.where.items() if k in WHOLE_CHAT or not v}

    def hear(self, text: str) -> Heard:
        heard = Heard(text)
        self.barred = scrolling(text, self.barred)
        for kind in heard.withheld:
            self.where.pop(kind, None)
            self.session.pop(kind, None)
        self.latest -= heard.withheld
        if heard.ask_first:
            self.where.clear()
            self.session.clear()
            self.latest = set()
            self.lasting = False
        for kind in heard.named - EVERY_TIME:
            self.where[kind] = ""
            if heard.again:
                self.session.setdefault(kind, {""})
        if heard.general:
            self.lasting = True
            if heard.again and not heard.refuses:
                for kind in heard.about - EVERY_TIME:
                    self.session.setdefault(kind, {""})
                for kind in self.latest - EVERY_TIME:
                    self.session.setdefault(kind, set()).add(self.latest_place)
        return heard

    def answer(self, text: str, asked: set[str], place: str) -> bool:
        """The user answered a question with more than yes or no. True if that allows what was asked."""
        if text == ALWAYS:
            self.keep(asked, place, True)
            return True
        self.latest = set()              # these words are about the question, not about what was allowed before it
        heard = self.hear(text)
        if heard.named:
            if heard.again and not heard.refuses and asked <= heard.named:
                self.keep(asked, place, True)
            return asked <= heard.named and self.covers(asked, place)
        if not heard.general:
            return False
        if heard.refuses:                # "no, and don't ask again"
            self.refuse(asked)
            return False
        if not (heard.permits or heard.agrees or asked <= WHOLE_CHAT | heard.about):   # "don't ask me again" alone could also mean no
            return False
        self.keep(asked, place, heard.again)
        return True

    def keep(self, asked: set[str], place: str, session: bool = False) -> None:
        for kind in asked - EVERY_TIME:
            self.where[kind] = place
            if session or self.lasting or kind in self.session:
                self.session[kind] = self.session.get(kind, set()) - {""} | {place}

    def refuse(self, asked: set[str]) -> None:
        self.lasting = False
        self.latest -= asked
        for kind in asked:
            self.where.pop(kind, None)
            self.session.pop(kind, None)

    def covers(self, asked: set[str], place: str) -> bool:
        if not asked or asked & EVERY_TIME:
            return False
        def may(kind: str) -> bool:
            if self.session.get(kind, set()) & {"", place}:
                return True
            return self.where[kind] in ("", place) if kind in self.where else self.lasting and kind in WHOLE_CHAT
        if not all(may(kind) for kind in asked):
            return False
        self.keep(asked, place)
        return True

    def __str__(self) -> str:
        return ", ".join(sorted({*self.where, *self.session}))
