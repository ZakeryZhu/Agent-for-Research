"""Per-turn cancellation and the public portion of the model output protocol."""

from contextvars import ContextVar
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .workspace import ChatTurn
import json
import re


STREAM_PROTOCOL_ERRORS = frozenset({
    'mixed_public_answer_and_tools', 'incomplete_tool_stream', 'missing_public_answer_marker',
    'model_stream_length', 'model_stream_content_filter',
})
UNCONFIRMED_ANSWER_REASONS = STREAM_PROTOCOL_ERRORS | {'cancelled','interrupted','model_request_failed'}


class TurnCancelled(RuntimeError):
    pass


TOOL_FINISH_REASONS = frozenset({'tool_calls', 'function_call'})


class IncompleteToolStream(ValueError):
    def __init__(self, issue, finish_reason):
        super().__init__('incomplete_tool_stream')
        known = TOOL_FINISH_REASONS | {'stop', 'length', 'content_filter'}
        if finish_reason is not None and not (isinstance(finish_reason, str) and finish_reason in known):
            finish_reason = 'other'
        self.diagnostics = {'tool_stream_issue': issue, 'finish_reason': finish_reason}


def raw_tool_arguments(answer):
    """Yield unmodified argument strings retained by either provider protocol.

    Never rely on LangChain's partial-JSON recovery as proof of valid wire JSON.
    Some Responses clients discard done-only arguments; missing raw data is not
    reconstructed, and unsupported parallel wrappers are never unpacked.
    """
    for chunk in getattr(answer, 'tool_call_chunks', None) or []:
        yield chunk.get('name'), chunk.get('args')
    content = getattr(answer, 'content', None)
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'function_call':
                yield block.get('name'), block.get('arguments')
    extra = getattr(answer, 'additional_kwargs', None) or {}
    for call in extra.get('tool_calls') or []:
        function = call.get('function') or {}
        yield function.get('name'), function.get('arguments')
    if extra.get('function_call'):
        function = extra['function_call']
        yield function.get('name'), function.get('arguments')


def validate_tool_stream(answer, finish_reason, *, require_finish=True):
    """Validate the whole batch before any tool can run, in both API modes."""
    calls = getattr(answer, 'tool_calls', None) or []
    invalid = getattr(answer, 'invalid_tool_calls', None) or []
    raw = list(raw_tool_arguments(answer))
    # 'parallel' is an upstream internal wrapper, not an application tool. Do
    # not manufacture IDs or execute nested calls, including apparently valid
    # fragments in an incomplete response. Wait until terminal for usage data.
    if any(call.get('name') == 'parallel' for call in [*calls, *invalid]) or any(name == 'parallel' for name, _ in raw):
        raise IncompleteToolStream('unexpected_parallel_wrapper', finish_reason)
    if finish_reason == 'length':
        return  # Existing bounded length recovery never executes this batch.
    if invalid:
        raise IncompleteToolStream('invalid_arguments', finish_reason)
    if not calls:
        if finish_reason in TOOL_FINISH_REASONS or raw:
            raise IncompleteToolStream('missing_calls', finish_reason)
        return
    # Metadata-free non-streamed test/custom adapters remain supported. An
    # explicit stop/filter/other finish never gets silently reinterpreted.
    if finish_reason not in TOOL_FINISH_REASONS and (require_finish or finish_reason is not None):
        raise IncompleteToolStream('unexpected_finish_reason', finish_reason)
    ids = set()
    for call in calls:
        call_id = call.get('id')
        if not call_id or not call.get('name', '').strip() or call_id in ids:
            raise IncompleteToolStream('invalid_call_identity', finish_reason)
        if not isinstance(call.get('args'), dict):
            raise IncompleteToolStream('invalid_arguments', finish_reason)
        ids.add(call_id)
    for _, arguments in raw:
        try:
            if not isinstance(arguments,str):raise TypeError('Tool arguments must be JSON text')
            args = json.loads(arguments)
        except (ValueError, TypeError, RecursionError):
            raise IncompleteToolStream('invalid_arguments', finish_reason) from None
        if not isinstance(args, dict):
            raise IncompleteToolStream('invalid_arguments', finish_reason)


active_turn:ContextVar['ChatTurn | None'] = ContextVar('active_research_turn', default=None)


def current_turn(task_id):
    turn = active_turn.get()
    return turn if turn is not None and turn.task_id == task_id else None


def check_cancelled(task_id):
    turn = current_turn(task_id)
    if turn is not None and turn.cancelled.is_set():
        raise TurnCancelled('cancelled')


def recognizable_answer(text):
    """Conservative fallback for prose whose optional public marker was omitted.

    This is used only after the provider finishes a segment without tool calls.
    It is not a classifier for arbitrary hidden reasoning: ambiguous fragments,
    model planning, structured records and tool arguments stay private. Native
    reasoning blocks are never passed to this function.
    """
    raw = text.lstrip()
    if not raw or raw.startswith(('{', '[', '```', '<')):
        return False
    heading = re.match(r'^#{1,6}\s+[^\n]+\n+', raw)
    body = raw[heading.end():] if heading else raw
    if body.lstrip().startswith(('{', '[', '```', '<')):
        return False
    # Check both the heading and the opening prose: a normal-looking title
    # cannot turn a subsequent planning monologue into a public answer.
    private_start = (r'(?i)(?:analysis|reasoning|thinking|thoughts?|plan|internal|tool[_ -]?(?:call|plan)|'
                r'chain.of.thought|let[’\']?s\s+(?:think|analy[sz]e)|'
                r'(?:I|We)\s+(?:need|should|must|will|have to)\b|'
                r'内部|思考过程|思考分析|推理过程|分析过程|工具计划|调用计划|研究计划|'
                r'分析\s*[:：\n]|思考\s*[:：\n]|推理\s*[:：\n]|'
                r'让我先|首先我需要|我(?:需要|应该|要先|将先)|我们(?:需要|应该|要先)|用户(?:要求|希望|问))')
    if any(re.match(private_start, re.sub(r'^[#*\s]+', '', text[:500]).strip())
           for text in (raw, body)):
        return False
    if re.search(r'(?i)<\s*/?\s*(?:think|analysis|reasoning)\b|'
                 r'^\s*(?:tool_calls?|function_call|reasoning_content)\s*[:=]', raw, re.M):
        return False
    # A heading plus actual prose covers long academic drafts. Plain prose also
    # qualifies, but isolated labels or a bare "I'll search" status do not.
    body = re.split(r'(?im)^\s*(?:\*\*)?SOURCES\s*:', body, maxsplit=1)[0]
    return len(body.strip()) >= 24 and bool(re.search(r'[。！？.!?](?:\s|$)|[。！？]', body))


class PublicAnswer:
    """Stream marked answers; recover clear unmarked prose after validation."""

    prefixes = ('RESEARCH_COMPLETE:', 'RESEARCH_STALLED:')
    footer = re.compile(r'(?im)^[ \t]*(?:\*\*)?SOURCES[ \t]*:')

    def __init__(self):
        self.raw = ''
        self.closed = False
        self.published = ''
        self.tools_seen = False

    def recover_unmarked(self, text):
        """Publish a buffered prose segment once, never private/tool content."""
        if self.published or self.tools_seen or not recognizable_answer(text):
            return ''
        self.raw = ''
        self.closed = False
        return self.add('RESEARCH_COMPLETE:\n' + text.lstrip())

    def reset_unpublished(self):
        """Discard private chunks only when replay cannot duplicate public text."""
        if self.published:
            raise ValueError('cannot_reset_published_answer')
        self.raw = ''
        self.closed = False
        self.tools_seen = False

    def add(self, text, *, tools=False):
        self.tools_seen = self.tools_seen or tools
        if self.closed or tools:
            self.closed = True
            return ''
        self.raw += text
        raw = self.raw.lstrip()
        prefix = next((p for p in self.prefixes if raw.startswith(p)), None)
        if prefix is None:
            if raw and not any(p.startswith(raw) for p in self.prefixes):
                self.closed = True
            return ''
        body = raw[len(prefix):].lstrip()
        footer = self.footer.search(body)
        if footer:
            body = body[:footer.start()]
            self.closed = True
        else:
            # Hold just a possible trailer prefix, never an entire answer line.
            tail = body.rsplit('\n', 1)[-1].strip().upper()
            if tail and any(p.startswith(tail) for p in ('SOURCES:', '**SOURCES:')):
                body = body[:len(body)-len(body.rsplit('\n', 1)[-1])]
        delta = body[len(self.published):]
        self.published = body
        return delta


def text_blocks(content):
    if isinstance(content, str):
        return content
    return ''.join(block.get('text', '') for block in content or []
                   if isinstance(block, dict) and block.get('type') == 'text')
