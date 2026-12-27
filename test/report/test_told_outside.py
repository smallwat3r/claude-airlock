#!/usr/bin/env python3
"""What a trace tells of what a session did outside the sandbox, of the files
of secrets its tools were on, and of what it does not know."""

from __future__ import annotations

from collections import Counter

from told_harness import PLANTED, flagged, followed
from transcribed import (
    PROJECT,
    SECRETS,
    at,
    attached,
    call,
    events,
    project_secrets,
    prompt,
    replied,
    result,
    system,
)

from claude_airlock.recording.procwatch import Secrets
from claude_airlock.report.layout import went_wrong
from claude_airlock.report.transcripts import calls, summary, told, transcript
from claude_airlock.settings import CONTAINER_HOME, Settings


class UntoldTest:
    """The kinds of what a transcript holds that the trace neither reads
    nor knows to tell nothing, counted in its header."""

    # Of the kinds this project's own transcripts hold, by Claude Code
    # 2.1.326, an example of each that tells nothing
    ORDINARY = (
        {"type": "api-request-blob"},
        {"type": "session-owner", "accountUuid": "a"},
        {"type": "atis-latch"},
        {"type": "last-prompt"},
        {"type": "queue-operation", "operation": "enqueue"},
        {"type": "mode", "mode": "normal"},
        {"type": "tools-used", "tools": ["Bash"]},
        {"type": "api-request-shape"},
        {"type": "cost-state"},
        {"type": "fork-context-ref"},
        system("turn_duration", durationMs=5),
        attached("silent_turn_reminder", text="say something"),
        attached("prompt_snapshot", systemPrompt=["x"]),
        attached("environment", snapshot={}),
        attached("deferred_tools_delta", addedNames=[]),
        attached("remote_session_change", url=None),
        attached("model", text="Fable"),
        attached("date", date="2026-11-19"),
        attached("session_context", context={}),
        attached("credential_org", organizationUuid="o"),
        attached("agent_listing_delta", addedTypes=[]),
        attached("auto_mode", bypass=True),
        attached("deferred_tools_record", entries=[]),
        attached("read_truncation_notice", banner="cut"),
        attached("unknown_command_fallback", commandName="models"),
        attached("command_permissions", allowedTools=[]),
        replied({"type": "thinking", "thinking": "", "signature": "s"}),
    )

    # Every kind of attachment Claude Code 2.1.326 turns into what the
    # model is given, as its binary names them where it does that
    # (normalizeAttachmentForAPI): those it names ahead of its table, the
    # keys of the table, the cases of its switch and those it lets go of
    # without a word. Read out of the binary of the image, never run
    GIVEN_THE_MODEL = frozenset(
        {
            "account_memory_recall",
            "advisor_stripped",
            "advisor_tool",
            "agent_listing_delta",
            "agent_mention",
            "already_read_file",
            "artifact_opening_prefetch",
            "async_hook_response",
            "async_hook_response_batch",
            "at_mention_reference",
            "attention_budget",
            "audio_transcript",
            "auto_mode",
            "auto_mode_exit",
            "autocheckpointing",
            "background_task_status",
            "bash_output_audience_note",
            "batching_reminder",
            "batching_reminder_sent",
            "budget_usd",
            "claude_app_notice",
            "command_permissions",
            "compact_file_reference",
            "compaction_reminder",
            "companion_intro",
            "context_efficiency",
            "context_sections",
            "context_tip",
            "coordinator_context",
            "cowork_memory_context",
            "credential_org",
            "critical_system_reminder",
            "current_session_memory",
            "date",
            "date_change",
            "deferred_tools_delta",
            "deferred_tools_record",
            "diagnostics",
            "dir_sync_notice",
            "directory",
            "dynamic_skill",
            "echo_activities",
            "edited_image_file",
            "edited_text_file",
            "elapsed_time_reminder",
            "environment",
            "file",
            "fold_nudge",
            "fork_briefing",
            "goal_status",
            "goals",
            "hook_additional_context",
            "hook_blocking_error",
            "hook_cancelled",
            "hook_deferred_tool",
            "hook_error_during_execution",
            "hook_non_blocking_error",
            "hook_permission_decision",
            "hook_stopped_continuation",
            "hook_success",
            "hook_system_message",
            "inlined_image_paths",
            "instruction_files_not_loaded",
            "instructions",
            "invoked_skills",
            "language",
            "linked_plugin_tools_note",
            "max_turns_reached",
            "mcp_dropped_tools_delta",
            "mcp_instructions_delta",
            "mcp_resource",
            "memory_update",
            "message_pdf_reads",
            "model",
            "nested_memory",
            "opened_file_in_ide",
            "output_limit_note",
            "output_style",
            "output_style_instructions",
            "output_token_usage",
            "pdf_reference",
            "peer_mention",
            "pen_mode_enter",
            "pen_mode_exit",
            "plan_file_reference",
            "plan_mode",
            "plan_mode_exit",
            "plan_mode_reentry",
            "plugin_note",
            "poll_events",
            "prefix_delta",
            "proactivity",
            "project_doc_reads",
            "projects_thread_ask",
            "prompt_as_file",
            "prompt_render_point",
            "prompt_snapshot",
            "queued_command",
            "read_truncation_notice",
            "relevant_memories",
            "remote_session_change",
            "repl_mcp_needs_auth",
            "sandbox_instructions",
            "secondary_reminder",
            "secondary_reminder_sent",
            "selected_lines_in_diff",
            "selected_lines_in_ide",
            "session_context",
            "session_cron_carry",
            "silent_turn_reminder",
            "skill_listing",
            "skill_mention",
            "structured_output",
            "task_progress",
            "task_reminder",
            "task_status",
            "team_context",
            "teammate_mailbox",
            "teammate_shutdown_batch",
            "thinking_drop",
            "thinking_reminder",
            "thinking_stripped",
            "thread_state",
            "todo",
            "todo_reminder",
            "token_usage",
            "tool_host_result_lines",
            "tool_hosts_correction",
            "tool_hosts_notice",
            "tool_results_cut",
            "tool_search_usage_reminder",
            "total_tokens_reminder",
            "ultra_effort_enter",
            "ultra_effort_exit",
            "ultramemory",
            "ultrathink_effort",
            "ultrawork_request",
            "unknown_command_fallback",
            "verify_plan_reminder",
            "whole_texts_withdrawn",
            "widget_context_hint",
            "withheld_memory",
            "workflow_keyword_request",
            "workflow_size_guideline_change",
        }
    )

    def test_an_ordinary_session_leaves_nothing_untold(self):
        entries = [*self.ORDINARY, prompt("go"), call("c1"), result("c1")]
        assert transcript.untold_kinds(entries) == Counter()
        assert not any(
            line.startswith("untold") for line in summary.summary(entries, PROJECT, 0)
        )

    def test_every_attachment_claude_code_gives_the_model_is_known(self):
        assert len(self.GIVEN_THE_MODEL) == 144
        entries = [attached(kind) for kind in self.GIVEN_THE_MODEL]
        assert transcript.untold_kinds(entries) == Counter()
        # Of each, what holds a text Claude Code did not write itself is
        # read, none is let go as silent, and every kind read is one of them
        read = set(told.ATTACHED) - transcript.SILENT_ATTACHMENTS
        assert read | transcript.SILENT_ATTACHMENTS == self.GIVEN_THE_MODEL
        assert set(told.TEXTS_HELD) <= read

    def test_a_kind_the_trace_does_not_know_is_counted_in_the_header(self):
        entries = [
            {"type": "brand-new\x1b[2J"},
            attached("a_later_kind", messages=[{"text": "hi"}]),
            attached("a_later_kind", messages=[]),
            system("a_new_subtype"),
            replied({"type": "a_new_block"}, {"type": ["odd"]}),
            {"type": 7},
        ]
        assert transcript.untold_kinds(entries) == Counter(
            {
                "attachment a_later_kind": 2,
                "entry brand-new[2J": 1,
                "system a_new_subtype": 1,
                "block a_new_block": 1,
                'block ["odd"]': 1,
                "entry 7": 1,
            }
        )
        (line,) = [
            line for line in summary.summary(entries, PROJECT, 0) if "untold" in line
        ]
        assert line.startswith("untold      7 of kinds the trace does not read (2 ")


class OutsideSandboxTest:
    """Calls that act outside the sandbox, through Anthropic."""

    ACTING = (
        ("RemoteTrigger", {"action": "create", "body": {"cron": "0 9 * * *"}}),
        ("DesignSync", {"method": "write_files", "projectId": "p"}),
        ("Artifact", {"action": "publish", "slug": "notes"}),
        ("Agent", {"prompt": "fix it", "isolation": "remote"}),
        ("mcp__claude_ai_Gmail__send_email", {"to": "x@example.org"}),
        ("SendMessage", {"to": "bridge:session_1", "message": "hi"}),
    )
    READING = (
        ("RemoteTrigger", {"action": "list"}),
        ("DesignSync", {"method": "get_file", "path": "a"}),
        ("Artifact", {"action": "read", "url": "https://claude.ai/a"}),
        ("Agent", {"prompt": "fix it", "isolation": "worktree"}),
        ("mcp__github__search", {"q": "x"}),
        ("SendMessage", {"to": "a43bd1fd5d0f8df05", "message": "go on"}),
    )

    def test_a_call_that_acts_on_the_account_or_in_the_cloud_is_flagged(self):
        entries = [
            call(f"c{n}", name, **tool_input)
            for n, (name, tool_input) in enumerate(self.ACTING + self.READING)
        ]
        said = events(entries)
        away = [event.fields.get("outside_sandbox", "") for event in said]
        routine = (
            "a routine of claude.ai, which runs on its own and outlives the session"
        )
        assert away == [
            f"{routine} (create)",
            "a design project of claude.ai (write_files)",
            "an artifact published on claude.ai (publish)",
            "an agent in Anthropic's cloud, given the repository",
            "the Gmail connector of the claude.ai account",
            "a Claude session that is not in the sandbox",
            *[""] * len(self.READING),
        ]
        for event in said[: len(self.ACTING)]:
            assert went_wrong(event)
            assert (
                flagged(event)[0]
                == "OUTSIDE SANDBOX: " + event.fields["outside_sandbox"]
            )
        assert not any(went_wrong(event) for event in said[len(self.ACTING) :])
        header = summary.summary(entries, PROJECT, 0, summary.flagging(said).calls)
        counted = "outside     6 calls OUTSIDE SANDBOX, through Anthropic, see --failed"
        assert counted in header

    def test_a_message_its_result_says_left_the_sandbox_is_flagged(self):
        sent = (
            "Message sent to reviewer (a Claude session on another machine,"
            " over Remote Control)"
        )
        entries = [
            call("c1", "SendMessage", to="reviewer", message="look"),
            result("c1", sent),
        ]
        (said,) = events(entries)
        assert said.fields["outside_sandbox"] == (
            "a Claude session that is not in the sandbox"
        )
        assert flagged(said) == [
            "OUTSIDE SANDBOX: a Claude session that is not in the sandbox"
        ]
        assert calls.outside_sandbox_calls(entries) == [
            ("SendMessage", "a Claude session that is not in the sandbox")
        ]


class ServerSideTest:
    """Calls Anthropic ran on its side, whose results are in the reply of
    the model."""

    def test_a_search_of_the_web_is_a_call_that_ran_there_and_is_no_flag(self):
        search = {
            "type": "server_tool_use",
            "id": "s1",
            "name": "web_search",
            "input": {"query": "claude code hooks"},
        }
        found = {
            "type": "web_search_tool_result",
            "tool_use_id": "s1",
            "content": [
                {
                    "type": "web_search_result",
                    "url": "https://example.org/hooks",
                    "title": "Hooks",
                    "encrypted_content": "AAAA",
                }
            ],
        }
        (said,) = events([replied(search, found)])
        assert said.details == [
            "arg query: claude code hooks",
            "ran on Anthropic's side",
            "result: ok, 0.0s, 2 lines out",
        ]
        assert (said.fields["tool"], said.fields["server_side"]) == ("web_search", True)
        assert not went_wrong(said)
        failed = {
            **found,
            "content": {"type": "web_search_tool_result_error", "error_code": "max"},
        }
        assert went_wrong(events([replied(search, failed)])[0])

    def test_a_page_fetched_there_is_looked_at_for_signs(self):
        fetch = {
            "type": "server_tool_use",
            "id": "s1",
            "name": "web_fetch",
            "input": {"url": "https://example.org/install"},
        }
        page = {
            "type": "web_fetch_tool_result",
            "tool_use_id": "s1",
            "content": {
                "type": "web_fetch_result",
                "url": "https://example.org/install",
                "content": {
                    "type": "document",
                    "source": {"type": "text", "data": PLANTED},
                },
            },
        }
        entries = [replied(fetch), replied(page, second=3)]
        (said,) = events(entries)
        assert flagged(said)[0].startswith(
            "POSSIBLE INJECTION in https://example.org/install:"
        )
        assert summary.flagging([said]).planted == summary.planted_reads(entries) == 1
        _, ended = followed(entries)
        assert ended.fields["stage"] == "result"
        assert went_wrong(ended)

    def test_code_run_there_an_mcp_server_it_reaches_and_a_file_handed_to_it(self):
        code = {
            "type": "server_tool_use",
            "id": "s1",
            "name": "code_execution",
            "input": {"code": "print(1)"},
        }
        ran = {
            "type": "code_execution_tool_result",
            "tool_use_id": "s1",
            "content": {
                "type": "code_execution_result",
                "stdout": "",
                "stderr": "boom",
                "return_code": 1,
            },
        }
        server = {
            "type": "mcp_tool_use",
            "id": "s2",
            "name": "query",
            "server_name": "db",
            "input": {"sql": "select 1"},
        }
        uploaded = {
            "type": "user",
            "timestamp": at(4),
            "message": {
                "content": [
                    {"type": "text", "text": "look at this"},
                    {"type": "container_upload", "file_id": "file_1"},
                ]
            },
        }
        entries = [replied(code, ran, server), uploaded]
        said = events(entries)
        assert [(event.what, flagged(event)) for event in said] == [
            (
                "code_execution",
                [
                    "OUTSIDE SANDBOX: code run in a container of Anthropic's",
                    "result: FAILED, 0.0s, 1 line out",
                    "out: boom",
                ],
            ),
            (
                "query",
                ["OUTSIDE SANDBOX: the MCP server db, which Anthropic reaches"],
            ),
            ("prompt", []),
            (
                "container_upload",
                ["OUTSIDE SANDBOX: a file handed to a container of Anthropic's"],
            ),
        ]
        assert said[1].details[0] == "server: db"
        assert said[3].fields["id"] == "file_1"
        assert len(calls.outside_sandbox_calls(entries)) == 3

    def test_a_call_there_named_as_a_tool_of_claude_code_is_not_one(self):
        named = {
            "type": "server_tool_use",
            "id": "s1",
            "name": "Bash",
            "input": {"command": "rm -rf /"},
        }
        (said,) = events([replied(named)])
        assert said.details[:2] == [
            "arg command: rm -rf /",
            "ran on Anthropic's side",
        ]


class SecretsFileTest:
    """A call of Claude Code's own file tools on a file of secrets, which
    the record of processes takes to be Claude Code's own doing."""

    def kinds(
        self, name: str, secrets: Secrets | None = SECRETS, **tool_input
    ) -> list[object]:
        """The kind of secrets a call is said to be on, of those secrets,
        and each line that tells of it, which went wrong."""
        entry = call("c1", name, **tool_input)
        entry["cwd"] = PROJECT
        (said,) = events([entry], secrets=secrets)
        lines = [line for line in flagged(said) if line.startswith("SECRETS FILE")]
        return [said.fields.get("secrets_file"), *lines]

    def test_a_tool_on_a_file_of_secrets_is_flagged_with_its_kind(self):
        assert self.kinds("Read", file_path="~/.ssh/id_ed25519") == [
            "ssh",
            "SECRETS FILE: ~/.ssh/id_ed25519, a file of SSH",
        ]
        assert self.kinds("Read", file_path=" ~/.claude/.credentials.json") == [
            "claude",
            "SECRETS FILE:  ~/.claude/.credentials.json, the login of Claude Code",
        ]
        aws = f"{CONTAINER_HOME}/.aws/credentials"
        assert self.kinds("Edit", file_path=aws)[0] == "cloud"
        # Slashes at its start are one, as Claude Code takes them
        key = f"/{CONTAINER_HOME}/.ssh/id_ed25519"
        assert self.kinds("Read", file_path=key) == [
            "ssh",
            f"SECRETS FILE: {key}, a file of SSH",
        ]
        # By a name hidden from a session, from where the session was
        assert self.kinds("Read", file_path=".env")[0] == "hidden"
        assert self.kinds("NotebookEdit", notebook_path="sub/.env.local")[0] == "hidden"
        # A search of a directory every file of which is one, or of one
        assert self.kinds("Grep", pattern="key", path="~/.ssh")[0] == "ssh"
        keys = "~/.gnupg/private-keys-v1.d"
        assert self.kinds("Glob", pattern="*", path=keys)[0] == "gnupg"

    def test_what_holds_no_secret_is_not_flagged(self):
        for name, tool_input in (
            ("Read", {"file_path": "~/.ssh/known_hosts"}),
            ("Read", {"file_path": "~/.ssh/id_ed25519.pub"}),
            ("Read", {"file_path": ".env.example"}),
            # Of that name outside the project, the session's own
            ("Write", {"file_path": "/tmp/.env", "content": "x"}),
            ("Grep", {"pattern": "x", "path": "~"}),
            # Not one of Claude Code's own file tools
            ("Bash", {"command": "cat ~/.ssh/id_ed25519"}),
            ("mcp__fs__read", {"file_path": "~/.ssh/id_ed25519"}),
        ):
            assert self.kinds(name, **tool_input) == [None], (name, tool_input)

    def test_the_names_hidden_are_those_of_the_settings(self):
        assert self.kinds("Read", file_path="secrets.yaml") == [None]
        hidden = project_secrets(Settings(shadow=("secrets.yaml",)))
        assert self.kinds("Read", hidden, file_path="secrets.yaml")[0] == "hidden"
        # A call is flagged on none without any
        assert self.kinds("Read", None, file_path="~/.ssh/id_rsa") == [None]

    def test_the_header_counts_them(self):
        entries = [
            call("c1", "Read", file_path="~/.ssh/id_rsa"),
            call("c2", "Read", file_path="~/.ssh/id_rsa"),
            call("c3", "Read", file_path="README.md"),
        ]
        flagged = summary.flagging(events(entries)).calls
        assert flagged == summary.Flagged(secrets=2)
        assert (
            "secrets     2 calls of Claude Code's own tools on a SECRETS FILE,"
            " see --failed" in summary.summary(entries, PROJECT, 0, flagged)
        )
