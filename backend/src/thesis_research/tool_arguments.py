"""Reject runaway tool arguments without altering prompts or tool schemas.

These conservative runtime bounds are not a model capability or output budget.
Queries, research notes, quotations and public prose have no length bound here.
"""

import json
from .streaming import IncompleteToolStream

PURPOSE_LIMIT = 4096
OUTSIDE_WHITESPACE_LIMIT = 2048
REFERENCE_ARGUMENT_LIMIT = 8192

READING_TOOLS = frozenset(
    {
        "search",
        "search_in_document",
        "get_chunk",
        "get_neighbors",
        "get_document_chunks",
        "paper_read",
        "get_table",
        "get_image",
        "library_retrieve",
        "read_tool_page",
        "read_online_paper",
    }
)
# Queries and per-paper research allocations may legitimately be long. The
# total-size fallback applies only to tools taking IDs, cursors and ranges.
REFERENCE_TOOLS = frozenset(
    {
        "get_chunk",
        "get_neighbors",
        "get_document_chunks",
        "paper_read",
        "get_table",
        "get_image",
        "read_tool_page",
    }
)


class ToolArgumentRunaway(IncompleteToolStream):
    def __init__(self, issue, tool, observed, limit):
        # Keep the existing user-facing error and retry-exhaustion protocol.
        super().__init__(issue, None)
        self.diagnostics.update(
            tool_argument_guard=True,
            tool=tool,
            observed_characters=observed,
            limit=limit,
        )


class _Arguments:
    """Incremental JSON lexer; not a partial-JSON repair or execution parser.

    Only a root string named purpose is length limited. JSON escapes count as
    decoded Unicode characters, including surrogate pairs split across chunks.
    Malformed JSON is still rejected by the existing completed-stream validator.
    """

    def __init__(self):
        self.name = ""
        self.total = 0
        self.pending = []
        self.depth = 0
        self.expect_key = False
        self.key = None
        self.in_string = False
        self.string_kind = None
        self.key_raw = ""
        self.escaped = False
        self.unicode_digits = None
        self.purpose_length = 0
        self.high_surrogate = False
        self.whitespace = 0

    def fail(self, issue, observed, limit):
        raise ToolArgumentRunaway(issue, self.name, observed, limit)

    def _decoded_character(self, codepoint):
        if self.string_kind != "purpose":
            return
        if 0xDC00 <= codepoint <= 0xDFFF and self.high_surrogate:
            self.high_surrogate = False
        else:
            self.purpose_length += 1
            self.high_surrogate = 0xD800 <= codepoint <= 0xDBFF
        if self.purpose_length > PURPOSE_LIMIT:
            self.fail("purpose_too_long", self.purpose_length, PURPOSE_LIMIT)

    def add(self, name, text):
        if name:
            self.name += name
        if not isinstance(text, str):
            return
        if self.name not in READING_TOOLS and self.name != "parallel":
            # A provider may split the function name or send arguments first.
            # Do not retain arbitrary record_findings bodies after its full name
            # is known and cannot become a reading-tool name.
            if not self.name or any(
                n.startswith(self.name) for n in READING_TOOLS | {"parallel"}
            ):
                self.pending.append(text)
            return
        if self.pending:
            text = "".join(self.pending) + text
            self.pending.clear()
        for char in text:
            self.total += 1
            if self.name in REFERENCE_TOOLS and self.total > REFERENCE_ARGUMENT_LIMIT:
                self.fail(
                    "reading_arguments_too_long", self.total, REFERENCE_ARGUMENT_LIMIT
                )
            if self.in_string:
                if self.string_kind == "key":
                    self.key_raw += char
                if self.unicode_digits is not None:
                    self.unicode_digits += char
                    if len(self.unicode_digits) == 4:
                        try:
                            value = int(self.unicode_digits, 16)
                        except ValueError:
                            value = 0  # Invalid escapes cannot become executable.
                        self._decoded_character(value)
                        self.unicode_digits = None
                    continue
                if self.escaped:
                    self.escaped = False
                    if char == "u":
                        self.unicode_digits = ""
                    else:
                        self._decoded_character(ord(char))
                    continue
                if char == "\\":
                    self.escaped = True
                elif char == '"':
                    self.in_string = False
                    if self.string_kind == "key":
                        try:
                            self.key = json.loads('"' + self.key_raw)
                        except ValueError:
                            self.key = None
                        self.expect_key = False
                    self.string_kind = None
                else:
                    self._decoded_character(ord(char))
                continue
            if char in " \t\r\n":
                self.whitespace += 1
                if self.whitespace >= OUTSIDE_WHITESPACE_LIMIT:
                    self.fail(
                        "tool_json_whitespace",
                        self.whitespace,
                        OUTSIDE_WHITESPACE_LIMIT,
                    )
                continue
            self.whitespace = 0
            if char == '"':
                self.in_string = True
                self.string_kind = (
                    "key"
                    if self.depth == 1 and self.expect_key
                    else "purpose"
                    if self.name in READING_TOOLS
                    and self.depth == 1
                    and self.key == "purpose"
                    else "other"
                )
                self.key_raw = ""
                self.purpose_length = 0
                self.high_surrogate = False
                self.escaped = False
                self.unicode_digits = None
            elif char in "{[":
                self.depth += 1
                if self.depth == 1:
                    self.expect_key = char == "{"
                    self.key = None
            elif char in "}]":
                self.depth -= 1
            elif char == "," and self.depth == 1:
                self.expect_key = True
                self.key = None


class ToolArgumentGuard:
    def __init__(self):
        self.calls = {}

    def add_chunk(self, chunk):
        for part in getattr(chunk, "tool_call_chunks", None) or []:
            index = part.get("index")
            key = (
                ("index", index)
                if index is not None
                else ("id", part.get("id") or "single")
            )
            state = self.calls.setdefault(key, _Arguments())
            state.add(part.get("name"), part.get("args") or "")

    @classmethod
    def check_answer(cls, answer):
        """Apply the same bounds to a complete streaming or non-streamed answer."""
        from .streaming import raw_tool_arguments

        raw = list(raw_tool_arguments(answer))
        for name, arguments in raw:
            _Arguments().add(name, arguments)
        if not raw:
            for call in getattr(answer, "tool_calls", None) or []:
                _Arguments().add(
                    call.get("name"), json.dumps(call.get("args"), ensure_ascii=False)
                )
