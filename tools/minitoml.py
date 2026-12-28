# Copyright (c) 2026 John LeClair
"""
minitoml.py - small, strict TOML reader for configuration files.

Used by novacfg.py only when neither tomllib (Python >= 3.11) nor tomli is
available. It implements the parts of TOML 1.0 that configuration files use
and rejects everything else with an error, rather than guessing:

  supported   comments, [tables], [[arrays of tables]], bare / quoted / dotted
              keys, "basic" and 'literal' strings, integers (decimal, 0x, 0o,
              0b, with _ separators), floats, booleans, arrays (may span
              lines), inline tables
  rejected    multi-line strings, dates/times, inf/nan

API: loads(text) -> dict, load(binary_file) -> dict, raising TOMLDecodeError,
the same as tomllib.
"""

import re

__all__ = ["loads", "load", "TOMLDecodeError"]


class TOMLDecodeError(ValueError):
    pass


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_INT = re.compile(r"[+-]?(?:0x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*|0o[0-7](?:_?[0-7])*|0b[01](?:_?[01])*"
                  r"|(?:0|[1-9](?:_?[0-9])*))(?![0-9A-Za-z_.:+-])")
_FLOAT = re.compile(r"[+-]?(?:0|[1-9](?:_?[0-9])*)(?:\.[0-9](?:_?[0-9])*)?(?:[eE][+-]?[0-9](?:_?[0-9])*)?"
                    r"(?![0-9A-Za-z_.:+-])")
_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


class _Parser:
    def __init__(self, text):
        self.s = text
        self.i = 0
        self.root = {}
        self.defined = set()        # ids of tables defined by a [header] or inline / array element
        self.frozen = set()         # ids of inline tables and static arrays (cannot be extended)

    # --- low level ---------------------------------------------------------
    def error(self, msg):
        line = self.s.count("\n", 0, self.i) + 1
        col = self.i - (self.s.rfind("\n", 0, self.i) + 1) + 1
        raise TOMLDecodeError(f"{msg} (at line {line}, column {col})")

    def peek(self, n=1):
        return self.s[self.i:self.i + n]

    def skip_ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t":
            self.i += 1

    def skip_comment(self):
        if self.peek() == "#":
            while self.i < len(self.s) and self.s[self.i] != "\n":
                if self.s[self.i] < " " and self.s[self.i] != "\t":
                    self.error("control character in comment")
                self.i += 1

    def skip_blank(self):
        """Whitespace, newlines and comments (inside arrays / between statements)."""
        while True:
            self.skip_ws()
            self.skip_comment()
            if self.peek() == "\n":
                self.i += 1
            elif self.peek(2) == "\r\n":
                self.i += 2
            else:
                return

    def end_of_line(self):
        self.skip_ws()
        self.skip_comment()
        if self.i >= len(self.s):
            return
        if self.peek() == "\n":
            self.i += 1
        elif self.peek(2) == "\r\n":
            self.i += 2
        else:
            self.error("expected end of line")

    # --- keys --------------------------------------------------------------
    def key_part(self):
        c = self.peek()
        if c == '"':
            return self.basic_string()
        if c == "'":
            return self.literal_string()
        m = _BARE_KEY.match(self.s, self.i)
        if not m:
            self.error("expected a key")
        self.i = m.end()
        return m.group(0)

    def key(self):
        parts = [self.key_part()]
        while True:
            self.skip_ws()
            if self.peek() != ".":
                return parts
            self.i += 1
            self.skip_ws()
            parts.append(self.key_part())

    # --- values ------------------------------------------------------------
    def basic_string(self):
        if self.peek(3) == '"""':
            self.error("multi-line strings are not supported")
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                self.error("unterminated string")
            c = self.s[self.i]
            if c == '"':
                self.i += 1
                return "".join(out)
            if c == "\n":
                self.error("newline in string")
            if c == "\\":
                e = self.s[self.i + 1:self.i + 2]
                if e in _ESCAPES:
                    out.append(_ESCAPES[e])
                    self.i += 2
                elif e in ("u", "U"):
                    n = 4 if e == "u" else 8
                    h = self.s[self.i + 2:self.i + 2 + n]
                    if not re.fullmatch(r"[0-9A-Fa-f]{%d}" % n, h):
                        self.error("bad unicode escape")
                    out.append(chr(int(h, 16)))
                    self.i += 2 + n
                else:
                    self.error("bad escape sequence")
                continue
            if c < " " and c != "\t":
                self.error("control character in string")
            out.append(c)
            self.i += 1

    def literal_string(self):
        if self.peek(3) == "'''":
            self.error("multi-line strings are not supported")
        end = self.s.find("'", self.i + 1)
        nl = self.s.find("\n", self.i + 1)
        if end < 0 or (0 <= nl < end):
            self.error("unterminated string")
        v = self.s[self.i + 1:end]
        self.i = end + 1
        return v

    def value(self):
        c = self.peek()
        if c == '"':
            return self.basic_string()
        if c == "'":
            return self.literal_string()
        if c == "[":
            return self.array()
        if c == "{":
            return self.inline_table()
        for word, v in (("true", True), ("false", False)):
            if self.s.startswith(word, self.i) and not _BARE_KEY.match(self.s, self.i + len(word)):
                self.i += len(word)
                return v
        m = _INT.match(self.s, self.i)
        if m:
            self.i = m.end()
            t = m.group(0).replace("_", "")
            sign = -1 if t[0] == "-" else 1
            t = t.lstrip("+-")
            return sign * int(t, 0) if t[:2] in ("0x", "0o", "0b") else sign * int(t)
        m = _FLOAT.match(self.s, self.i)
        if m:
            self.i = m.end()
            return float(m.group(0).replace("_", ""))
        self.error("unsupported or invalid value (dates, inf and nan are not supported)")

    def array(self):
        self.i += 1
        out = []
        while True:
            self.skip_blank()
            if self.peek() == "]":
                self.i += 1
                break
            out.append(self.value())
            self.skip_blank()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() == "]":
                self.i += 1
                break
            else:
                self.error("expected ',' or ']' in array")
        self.frozen.add(id(out))
        return out

    def inline_table(self):
        self.i += 1
        t = {}
        self.skip_ws()
        if self.peek() == "}":
            self.i += 1
        else:
            while True:
                self.skip_ws()
                k = self.key()
                self.skip_ws()
                if self.peek() != "=":
                    self.error("expected '=' in inline table")
                self.i += 1
                self.skip_ws()
                self.assign(t, k, self.value())
                self.skip_ws()
                if self.peek() == ",":
                    self.i += 1
                elif self.peek() == "}":
                    self.i += 1
                    break
                else:
                    self.error("expected ',' or '}' in inline table")
        self.frozen.add(id(t))
        return t

    # --- structure ---------------------------------------------------------
    def descend(self, table, part, implicit=True):
        """Follow / create one key level for a header or dotted key."""
        if part not in table:
            table[part] = {}
            return table[part]
        v = table[part]
        if isinstance(v, list) and id(v) not in self.frozen:     # array of tables: use the last one
            return v[-1]
        if not isinstance(v, dict) or id(v) in self.frozen:
            self.error(f"key '{part}' is already defined as a value")
        return v

    def assign(self, table, keys, v):
        for p in keys[:-1]:
            table = self.descend(table, p)
        if keys[-1] in table:
            self.error(f"duplicate key '{keys[-1]}'")
        table[keys[-1]] = v

    def parse(self):
        current = self.root
        while True:
            self.skip_blank()
            if self.i >= len(self.s):
                return self.root
            if self.peek(2) == "[[":
                self.i += 2
                self.skip_ws()
                k = self.key()
                self.skip_ws()
                if self.peek(2) != "]]":
                    self.error("expected ']]'")
                self.i += 2
                parent = self.root
                for p in k[:-1]:
                    parent = self.descend(parent, p)
                arr = parent.setdefault(k[-1], [])
                if not isinstance(arr, list) or id(arr) in self.frozen:
                    self.error(f"'{'.'.join(k)}' is not an array of tables")
                current = {}
                arr.append(current)
                self.defined.add(id(current))
            elif self.peek() == "[":
                self.i += 1
                self.skip_ws()
                k = self.key()
                self.skip_ws()
                if self.peek() != "]":
                    self.error("expected ']'")
                self.i += 1
                t = self.root
                for p in k:
                    t = self.descend(t, p)
                if id(t) in self.defined:
                    self.error(f"table '{'.'.join(k)}' defined twice")
                self.defined.add(id(t))
                current = t
            else:
                k = self.key()
                self.skip_ws()
                if self.peek() != "=":
                    self.error("expected '='")
                self.i += 1
                self.skip_ws()
                self.assign(current, k, self.value())
            self.end_of_line()


def loads(text):
    if not isinstance(text, str):
        raise TypeError("loads() expects str")
    return _Parser(text).parse()


def load(fp):
    return loads(fp.read().decode("utf-8"))
