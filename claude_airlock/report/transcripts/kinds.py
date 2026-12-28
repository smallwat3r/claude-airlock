"""The kinds of what Claude Code writes that the launcher tells apart by
name, each the "type" of a JSON object: an entry of a transcript, which
is also what claude says over the pipe of a chat (see Entry), a block of
the content of a message (see Block), and an event of a reply streamed as
the model makes it (see Streamed). And its tools the launcher treats in a
way of their own, by the name of a call (see Tool).

Each is a StrEnum, equal to the string it stands for: compared with what
a JSON object holds as it is, and written as that string. A kind not
here is not one the launcher reads by its name: the kinds known to tell
nothing (SILENT_ENTRIES of transcript.py) and those of an attachment
(ATTACHED of told.py) are listed where they are read."""

from __future__ import annotations

import enum


class Entry(enum.StrEnum):
    """An entry of a transcript, by its type: of the conversation, a
    prompt or a result given back (USER), what the model made (ASSISTANT),
    what Claude Code says of the session (SYSTEM) and what it put before
    the model (ATTACHMENT). Of its books, the title it gave the
    conversation (AI_TITLE), the latest prompt (LAST_PROMPT), a prompt
    queued while a turn ran (QUEUE_OPERATION) and what the session cost
    (COST_STATE)."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    ATTACHMENT = "attachment"
    AI_TITLE = "ai-title"
    LAST_PROMPT = "last-prompt"
    QUEUE_OPERATION = "queue-operation"
    COST_STATE = "cost-state"


class Block(enum.StrEnum):
    """A block of the content of a message, by its type. What is said
    (TEXT), thought (THINKING, REDACTED_THINKING) and shown (IMAGE,
    DOCUMENT); a call of a tool of Claude Code's (TOOL_USE) and its result
    (TOOL_RESULT); a call that ran on Anthropic's side (SERVER_TOOL_USE,
    MCP_TOOL_USE) and its result, next to it in the same reply (those
    ending _RESULT, see SERVER_RESULTS of outcomes.py); and a file a prompt
    hands to the container those calls run code in (CONTAINER_UPLOAD)."""

    TEXT = "text"
    THINKING = "thinking"
    REDACTED_THINKING = "redacted_thinking"
    IMAGE = "image"
    DOCUMENT = "document"
    TOOL_USE = "tool_use"
    TOOL_RESULT = "tool_result"
    SERVER_TOOL_USE = "server_tool_use"
    MCP_TOOL_USE = "mcp_tool_use"
    WEB_SEARCH_RESULT = "web_search_tool_result"
    WEB_FETCH_RESULT = "web_fetch_tool_result"
    CODE_EXECUTION_RESULT = "code_execution_tool_result"
    BASH_CODE_EXECUTION_RESULT = "bash_code_execution_tool_result"
    TEXT_EDITOR_CODE_EXECUTION_RESULT = "text_editor_code_execution_tool_result"
    TOOL_SEARCH_RESULT = "tool_search_tool_result"
    MCP_TOOL_RESULT = "mcp_tool_result"
    ADVISOR_RESULT = "advisor_tool_result"
    CONTAINER_UPLOAD = "container_upload"


class Streamed(enum.StrEnum):
    """An event of a reply as the model streams it, by its type: a message
    that starts and one that stops, and of each block of its content its
    start, each piece of it (a delta) and its end."""

    MESSAGE_START = "message_start"
    MESSAGE_STOP = "message_stop"
    BLOCK_START = "content_block_start"
    BLOCK_DELTA = "content_block_delta"
    BLOCK_STOP = "content_block_stop"


class Tool(enum.StrEnum):
    """A tool of Claude Code's, by the name its calls have: those that run
    a command in a shell (BASH, MONITOR), those that read, search or write
    files, those that start an agent, the second by the name it had before
    (AGENT, TASK), the one that writes to another session (SEND_MESSAGE),
    and what it asks of the user or notes for itself. Those that act on
    claude.ai are listed where that is told, see ACTING_AWAY of calls.py."""

    BASH = "Bash"
    MONITOR = "Monitor"
    READ = "Read"
    GREP = "Grep"
    GLOB = "Glob"
    EDIT = "Edit"
    MULTI_EDIT = "MultiEdit"
    WRITE = "Write"
    NOTEBOOK_EDIT = "NotebookEdit"
    AGENT = "Agent"
    TASK = "Task"
    SEND_MESSAGE = "SendMessage"
    TODO_WRITE = "TodoWrite"
    ASK_USER_QUESTION = "AskUserQuestion"
    EXIT_PLAN_MODE = "ExitPlanMode"
