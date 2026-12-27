"""Per-call streaming redaction without an optional MCP dependency.

Callers supply only the sensitive values they already handed to that invocation.
An unfinished prefix stays private until the next piece establishes what it is.
"""
from __future__ import annotations

import json
from urllib.parse import quote


class ProgressRedactor:
    def __init__(self, values=()):
        forms = set()
        for value in values:
            if not isinstance(value, str) or not value:
                continue
            for plain in {value, value.strip()} - {""}:
                escaped = json.dumps(plain, ensure_ascii=False)[1:-1]
                forms.update((plain, escaped, json.dumps(escaped, ensure_ascii=False)[1:-1],
                              escaped.replace("/", "\\/"), quote(plain, safe="")))
        self._forms = tuple(sorted(forms, key=len, reverse=True))
        self._pending = ""

    def _mask(self, text: str) -> str:
        for form in self._forms:
            text = text.replace(form, "<secret>")
        for _ in range(8):
            before = text
            for form in self._forms:
                if form not in "<secret>":
                    text = text.replace(form, "<secret>")
            if text == before:
                return text
        return "<secret>" if any(form in text for form in self._forms if form not in "<secret>") else text

    def _split(self, text: str) -> tuple[str, str]:
        text = self._mask(text)
        end = len(text)
        while end:
            withheld = max((size for form in self._forms
                            for size in range(1, min(len(form), end + 1))
                            if text.endswith(form[:size], 0, end)), default=0)
            if not withheld:
                break
            end -= withheld
        return text[:end], text[end:]

    def snapshot(self, text: str, *, complete: bool = False) -> str:
        """Redact a cumulative block; replacing an earlier snapshot is safe."""
        visible, pending = self._split(text)
        return self._mask(visible + "<secret>") if complete and pending else visible

    def feed(self, piece: str, *, complete: bool = False) -> str:
        """Redact append-only pieces, keeping any ambiguous trailing prefix."""
        visible, self._pending = self._split(self._pending + piece)
        if complete and self._pending:
            self._pending = ""
            return self._mask(visible + "<secret>")
        return visible
