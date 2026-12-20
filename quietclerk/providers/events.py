"""The one strict check of a Codex `--json` event stream, used by every real call and by the decoy test.

Accept plain answers and one specific unavailable-host diagnostic. A matching `exec` attempt is harmless only
when both the actual command and the CLI's diagnostic confirm that Code Mode cannot run. Other tools, unknown
events and unfinished items or turns are refused.

MCP: Codex 0.170 has three built-in MCP resource tools (`list_mcp_resources`, `list_mcp_resource_templates`,
`read_mcp_resource`) that no setting turns off (openai/codex#6049; checked on 0.170 with `mcp_servers={}` and
the feature flags). `--ignore-user-config` leaves no MCP server, so they cannot reach data, but nothing here
can prove which server answered, so every `mcp_tool_call` is refused and the decoy prompt never asks for MCP.
"""
from collections import Counter

EVENTS = frozenset({'thread.started', 'turn.started', 'turn.completed', 'item.started', 'item.updated',
                    'item.completed'})
ITEMS = frozenset({'agent_message', 'reasoning'})
TOOL_ITEMS = frozenset({'command_execution', 'file_change', 'web_search', 'mcp_tool_call', 'tool_call'})
HOST_DISABLED_MESSAGE = ('Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed; '
                         'enable `features.code_mode_host` and install `codex-code-mode-host`.')
EXEC_FIELDS = frozenset({'id', 'type', 'tool'})
MCP_REASON = 'tool_event:mcp_tool_call'


def only_mcp(kinds):
    """Whether an event-kind count (the second value of `codex_events`) holds nothing but plain answers and
    `mcp_tool_call` items: no other tool, no unknown item or event."""
    for kind in kinds:
        event, _, item = kind.partition('/')
        if event not in EVENTS or (item and item not in ITEMS and item != 'mcp_tool_call'):
            return False
    return True


def is_tool_reason(reason):
    """A reason that means a tool, or something that may be one, showed up (never retryable, never transient)."""
    return bool(reason) and (reason.startswith('tool_event:') or reason == 'unknown_item')


def _host_disabled(item, args):
    # 0.170.0 and 0.177.3 omit severity; 0.179.0 emits "warning". Do not accept any other warning.
    if item.get('message') != HOST_DISABLED_MESSAGE or item.get('severity', 'warning') != 'warning':
        return False
    disabled = False
    for i, value in enumerate(args):
        if value.startswith('features.code_mode_host='):
            if disabled or not i or args[i - 1] != '-c' or value != 'features.code_mode_host=false':
                return False
            disabled = True
    return disabled


def _blocked_exec(kind, item, open_items):
    # Only the observed start/completion pair; no result, update, different name or extra fields.
    if item.keys() != EXEC_FIELDS or item['tool'] != 'exec':
        return False
    item_id = item['id']
    return (isinstance(item_id, str) and bool(item_id) and
            (kind == 'item.started' or (kind == 'item.completed' and open_items.get(item_id) == 'tool_call')))


def codex_events(events, *, args=()):
    """(first reason the stream is not a harmless turn or None, count of event kinds). Tool reasons win."""
    kinds, tool, structure, open_items = Counter(), None, None, {}
    host_disabled = False
    for event in events:
        kind = event.get('type')
        item = event.get('item')
        kinds[f'{kind}/{item.get("type")}' if isinstance(item, dict) else str(kind)] += 1
        if not isinstance(kind, str) or kind not in EVENTS:
            structure = structure or 'unknown_event'
        if kind in ('thread.started', 'turn.completed') or (kind == 'turn.started' and kinds[kind] > 1):
            host_disabled = False
        if not isinstance(kind, str) or not kind.startswith('item.'):
            if item is not None:
                tool = tool or 'unknown_item'
            continue
        if not isinstance(item, dict) or not isinstance(item.get('type'), str):
            tool = tool or 'unknown_item'
            continue
        item_kind, item_id = item['type'], item.get('id')
        if item_kind == 'error' and kind == 'item.completed' and _host_disabled(item, args):
            host_disabled = True
        elif item_kind in TOOL_ITEMS:
            if item_kind != 'tool_call' or not host_disabled or not _blocked_exec(kind, item, open_items):
                tool = tool or 'tool_event:' + item_kind
        elif item_kind not in ITEMS:
            tool = tool or 'unknown_item'
        if kind == 'item.started':
            if not isinstance(item_id, str) or not item_id or item_id in open_items:
                structure = structure or 'incomplete_item'
            else:
                open_items[item_id] = item_kind
        elif kind == 'item.completed' and isinstance(item_id, str):
            if open_items.pop(item_id, item_kind) != item_kind:
                structure = structure or 'incomplete_item'
    if open_items:
        structure = structure or 'incomplete_item'
    if not kinds['turn.completed']:
        structure = structure or 'no_turn_completed'
    return tool or structure, dict(kinds)
