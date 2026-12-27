#!/usr/bin/env python3
"""No shape of what a session is told stops the reading of it."""

from __future__ import annotations

import json
from typing import Any

from told_harness import ODD, hunk
from transcribed import PROJECT, attached, call, events, prompt, replied, result, system

from claude_airlock.report.layout import Layout, event_json
from claude_airlock.report.transcripts import (
    calls,
    given,
    hooks,
    summary,
    told,
    transcript,
)
from claude_airlock.report.transcripts.transcript import Renewed, WalkOptions

# The fields of a skill Claude Code gives again after a compaction
SKILL = ("name", "path", "content")


def hooks_read() -> frozenset[str]:
    """The kinds of attachment of a hook that ran, as hooks.py reads them."""
    return hooks.HOOK_RUNS


class HostileTest:
    """A transcript is the session's to write: no shape of these entries
    stops the reading, and none of them reaches a terminal as it is."""

    def test_no_shape_of_what_is_told_stops_the_reading(self):
        kinds = (
            "instructions",
            "mcp_instructions_delta",
            "skill_listing",
            "queued_command",
            "edited_text_file",
            "diagnostics",
            "thinking_drop",
            *given.GIVING,
            *told.TEXTS_HELD,
        )
        keys = (
            "files",
            "addedNames",
            "removedNames",
            "names",
            "skillCount",
            "prompt",
            "commandMode",
            "filename",
            "newlyDropped",
            "skills",
            "memories",
            "content",
            "server",
            "uri",
            "hookEvent",
            "hookName",
            "plugin",
            # Of the texts of TEXTS_HELD
            "snippet",
            "addedBlocks",
            "displayPath",
            "path",
            "filePath",
            "planContent",
            "planFilePath",
            "taskId",
            "description",
            "deltaSummary",
            "summary",
            "source",
            "messages",
            "envelopes",
            "sections",
            "slug",
            "text",
            "style",
            "turnReminder",
            "skillNames",
            "skillDir",
            "language",
        )
        entries: list[dict] = [{"type": "attachment", "attachment": odd} for odd in ODD]
        for odd in ODD:
            entries += [attached(kind, **dict.fromkeys(keys, odd)) for kind in kinds]
            entries += [
                attached("instructions", files=[odd, {"path": odd, "type": odd}])
            ]
            # A mode named as each kind of event the launcher has
            entries += [
                attached("queued_command", commandMode=kind, prompt=odd)
                for kind in ("instructions", "mcp_instructions", "skills", "told")
            ]
            entries += [
                attached("diagnostics", files=[{"uri": odd, "diagnostics": [odd]}])
            ]
            entries += [
                attached("invoked_skills", skills=[odd, dict.fromkeys(SKILL, odd)]),
                attached("relevant_memories", memories=[odd, {"path": odd}]),
                attached("mcp_resource", content={"contents": [odd, {"text": odd}]}),
                attached(
                    "hook_additional_context", content=[odd, "said"], hookName=odd
                ),
                attached("plugin_note", content=[odd], plugin=odd),
                attached("file", content={"type": odd, "file": odd}),
                attached("file", content={"file": {"content": odd, "cells": [odd]}}),
                attached("mcp_instructions_delta", addedNames=["a"], addedBlocks=[odd]),
                attached("teammate_mailbox", messages=[odd, {"from": odd}]),
                attached("output_style_instructions", style={"name": odd}),
                # What a call gave the model in the user's name
                {
                    "type": "user",
                    "isMeta": odd,
                    "sourceToolUseID": odd,
                    "message": {"content": odd},
                },
                {
                    "type": "user",
                    "isMeta": True,
                    "sourceToolUseID": "s1",
                    "message": {"content": [odd, {"type": "text", "text": odd}]},
                },
            ]
            entries += [
                {"type": "attachment", "attachment": {"type": odd}},
                {"type": "system", "subtype": odd},
                {
                    "type": "system",
                    "subtype": "api_error",
                    "error": odd,
                    "retryInMs": odd,
                },
                {
                    "type": "system",
                    "subtype": "compact_boundary",
                    "compactMetadata": odd,
                },
                {"type": "permission-mode", "permissionMode": odd},
                {"type": "api-request", "params": odd, "querySource": odd},
                {"type": "api-request", "params": {"model": odd, "output_config": odd}},
                call("c", command="x"),
                result("c", toolUseResult=odd, permissionDecision=odd),
                call("d", command="x"),
                result(
                    "d",
                    toolUseResult={
                        "bashEditDiff": {
                            "files": [odd, {"filePath": odd, "hunks": [odd]}]
                        },
                        "interrupted": odd,
                        "returnCodeInterpretation": odd,
                        "persistedOutputPath": odd,
                        "persistedOutputSize": odd,
                    },
                    permissionDecision=dict.fromkeys(
                        ("decision", "source", "grantScope"), odd
                    ),
                ),
                call("e", command="x"),
                result("e", toolUseResult={"bashEditDiff": odd}),
                call("f", command="x"),
                result(
                    "f",
                    toolUseResult={
                        "bashEditDiff": {
                            "changedFiles": odd,
                            "files": [
                                {
                                    "filePath": "/p/x",
                                    "hunks": [{**hunk(), "lines": odd}],
                                }
                            ],
                        }
                    },
                ),
            ]
        entries += self.newer()
        layout = Layout()
        for verbose in (False, True):
            found = events(entries, verbose)
            walk = transcript.Walk(
                PROJECT, WalkOptions(verbose, live=True, budget=Renewed())
            )
            found += [event for entry in entries for event in walk.take(entry)]
            for event in found:
                json.loads(event_json("s", event))
                for line in layout.event(event):
                    assert "\x1b" not in line
            summary.planted_shown(found)
            summary.flagged_shown(found)
        summary.summary(entries, PROJECT, 0)
        summary.planted_reads(entries)
        calls.outside_sandbox_calls(entries)

    def newer(self) -> list[dict]:
        """The entries of the hooks, the system, the session, the origins
        and the blocks of what ran on Anthropic's side, each value odd."""
        hook_keys = (
            "hookName",
            "hookEvent",
            "command",
            "stdout",
            "stderr",
            "exitCode",
            "durationMs",
            "content",
            "blockingError",
            "message",
            "timedOut",
            "timeoutMs",
            "toolName",
            "response",
        )
        system_keys = (
            "hookCount",
            "hookInfos",
            "hookErrors",
            "preventedContinuation",
            "stopReason",
            "hookLabel",
            "totalDurationMs",
            "cron",
            "prompt",
            "taskId",
            "writtenPaths",
            "url",
            "provider",
            "repo",
            "identifier",
            "action",
            "branch",
            "tool_name",
            "decision_reason",
            "message",
            "originalModel",
            "fallbackModel",
            "trigger",
            "apiRefusalCategory",
        )
        subtypes = (
            "stop_hook_summary",
            "scheduled_task_fire",
            "memory_saved",
            "bridge_status",
            "code_change_published",
            "permission_denied",
            "model_fallback",
            "model_refusal_fallback",
        )
        entries: list[dict] = []
        for value in ODD:
            # Of any shape, as a value of a transcript is
            odd: Any = value
            entries += [
                attached(kind, **dict.fromkeys(hook_keys, odd))
                for kind in (*hooks_read(), "hook_permission_decision")
            ]
            entries += [
                attached("hook_blocking_error", blockingError={"blockingError": odd}),
                attached("async_hook_response", response={"hookSpecificOutput": odd}),
                system("stop_hook_summary", hookInfos=[odd, {"command": odd}]),
            ]
            entries += [
                system(subtype, **dict.fromkeys(system_keys, odd))
                for subtype in subtypes
            ]
            entries += [
                {"type": "pr-link", "prUrl": odd, "prNumber": odd},
                {"type": "bridge-session", "bridgeSessionId": odd},
                {"type": odd},
                prompt("x", origin=odd),
                prompt("x", origin={"kind": odd, "from": odd}),
                {"type": "user", "origin": {"kind": "peer"}, "message": odd},
                {
                    "type": "user",
                    "origin": {"kind": "peer"},
                    "message": {"content": odd},
                },
                attached(
                    "queued_command", commandMode="prompt", prompt=odd, origin=odd
                ),
                replied(
                    {"type": "server_tool_use", "id": odd, "name": odd, "input": odd},
                    {
                        "type": "mcp_tool_use",
                        "id": "m",
                        "server_name": odd,
                        "name": "x",
                    },
                    {
                        "type": "web_fetch_tool_result",
                        "tool_use_id": odd,
                        "content": odd,
                    },
                    {
                        "type": "code_execution_tool_result",
                        "tool_use_id": "m",
                        "content": {
                            "content": [odd, {"source": odd}],
                            "return_code": odd,
                        },
                    },
                    {"type": odd},
                ),
                {
                    "type": "user",
                    "message": {
                        "content": [{"type": "container_upload", "file_id": odd}]
                    },
                },
                call("g", "Read", file_path=odd),
                call("h", "Grep", path=odd, pattern=odd),
                call("i", "SendMessage", to=odd),
                call("j", "RemoteTrigger", action=odd),
                call("k", "Agent", isolation=odd),
                result("i", odd),
            ]
        # Nested as deep as a transcript can be read
        deep: object = "x"
        for _ in range(500):
            deep = {"content": deep}
        entries.append(
            replied(
                {"type": "web_fetch_tool_result", "tool_use_id": "z", "content": deep}
            )
        )
        return entries
