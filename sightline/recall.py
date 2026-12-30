"""Finds the lines that matter now in everything that was read in this chat.

A model that gets hundreds of thousands of tokens overlooks a line far back and may make up a value instead. So what the screen asks for is
looked up here, on this PC, and those lines go along beside the screen. That also finds text that no longer fits in what the model gets."""
from __future__ import annotations

import re

_WORD = re.compile(r"\w+(?:[-./]\w+)*")
_NUMBER = re.compile(r"\d")
HEAD = "All the words in the window"          # how a read text begins


def words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def parts(word: str) -> list[str]:
    """3-972 can also be asked for as page 3, entry 972."""
    return [p for p in re.split(r"[-./]", word) if p] if _NUMBER.search(word) else []


class Recall:
    MOST = 40_000_000       # characters kept; the older half goes above that
    FEW = 12                # more lines than this that fit equally well tell nothing

    def __init__(self) -> None:
        self.rows: list[tuple[str, str]] = []        # title and line, oldest first
        self.at: dict[str, set[int]] = {}            # the lines that have a word
        self.known: set[tuple[str, str]] = set()
        self.size = 0

    def add(self, title: str, lines: list[str]) -> None:
        for line in lines:
            if not line.strip() or line.startswith(HEAD) or (title, line) in self.known:
                continue
            self.known.add((title, line))
            for word in words(line):
                for w in {word, *parts(word)}:
                    self.at.setdefault(w, set()).add(len(self.rows))
            self.rows.append((title, line))
            self.size += len(line)
        if self.size > self.MOST and len(self.rows) > 1:
            kept = self.rows[-(len(self.rows) // 2):]
            self.__init__()
            for t, line in kept:
                self.add(t, [line])      # half as many each time, so this ends

    def own(self, labels: list[str]) -> set[int]:
        """The lines that are only the form itself, which was read too: its labels, with what was filled in so far."""
        names, starts = set(labels), tuple(x + " = " for x in labels)
        return {n for x in names for w in list(words(x))[:1] for n in self.at.get(w, ())
                if all(part.strip() in names or part.strip().startswith(starts) for part in self.rows[n][1].split(" | "))}

    def find(self, query: str, own: set[int] = frozenset(), most: int = 3) -> list[tuple[str, str]]:
        """The lines that have the rarest words of the query together, the newest first. Nothing when that could be anything."""
        at = {w: self.at.get(w, set()) - own for w in words(query)}
        numbers = re.findall(r"\d+", query)
        for a, b in zip(numbers, numbers[1:]):       # "page 3, entry 72" for 3-72
            at.update({w: rows for sign in "-./" if (rows := self.at.get(w := a + sign + b, set()) - own)})
        if any(_NUMBER.search(w) and len(w) > 2 and not rows for w, rows in at.items()):
            return []                                # the very thing it names was never read
        found, used, number = set(), 0, False
        for word in sorted((w for w in at if at[w]), key=lambda w: (len(at[w]), w)):
            both = found & at[word] if used else at[word]
            if both:
                found, used, number = both, used + 1, number or bool(_NUMBER.search(word) and len(word) > 2)
        if not number and used < 2 or len(found) > self.FEW:
            return []
        return [self.rows[n] for n in sorted(found, reverse=True)[:most]]

    def beside(self, asked: list[str], fields: list[str]) -> tuple[str, list[str]]:
        """What to tell the model about these texts, and the `fields` for which there is nothing."""
        labels = [x for x in dict.fromkeys(fields + asked) if len(x) > 3][:300]
        own, lines, told, nothing = self.own(labels), [], set(), []
        for query in labels:
            found = self.find(query, own)
            if not found and query in fields:
                nothing.append(query)
            new = [x for x in found if query in fields or x not in told]     # each field gets its own line, also when another has it too
            told.update(new)
            if new and len(lines) < 80:
                lines.append(f'"{query[:120]}": ' + " // ".join(f'{line[:400]} (from "{title[:50]}")' for title, line in new))
        if nothing:
            lines.append("Not found by its words: " + ", ".join(f'"{x[:80]}"' for x in nothing[:30]) + ". It may be there under another name: look for it above. If you do not see it, leave the field empty")
        return "\n".join(lines), nothing
