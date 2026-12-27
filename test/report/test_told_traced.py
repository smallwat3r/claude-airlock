#!/usr/bin/env python3
"""What --trace shows of what a session was told, and of what it flags."""

from __future__ import annotations

import json

import pytest
from harness import LauncherTest
from told_harness import changed, hunk
from transcribed import at, attached, call, hook, prompt, result, sent, system


class TraceTest(LauncherTest):
    """The same through --trace: the header, and what --failed keeps."""

    SESSION = "3fa9c0de-0000-4000-8000-000000000000"

    @pytest.fixture(autouse=True)
    def traced_session(self, sandbox: None) -> None:
        beyond = {"filePath": "/home/me/.bashrc", "hunks": [hunk("+x")]}
        refusal = {"decision": "reject", "source": "user_reject"}
        self.write_transcript(
            self.SESSION,
            [
                prompt("go", permissionMode="default"),
                attached(
                    "instructions", files=[{"path": "/p/CLAUDE.md", "type": "Project"}]
                ),
                call("c1", command="echo x >> ~/.bashrc"),
                result("c1", toolUseResult=changed(beyond)),
                call("c2", second=3, command="rm -rf /"),
                result("c2", "no", second=4, failed=True, permissionDecision=refusal),
                {"type": "permission-mode", "permissionMode": "bypassPermissions"},
                {
                    "type": "system",
                    "subtype": "api_error",
                    "timestamp": at(5),
                    "error": "down",
                },
            ],
        )

    def test_the_header_counts_what_commands_wrote_and_what_was_refused(self):
        header = self.launch("--trace").stdout
        for expected in (
            "# refused     1 calls were not allowed to run",
            "# instructions read\n#   /p/CLAUDE.md (Project)",
            "# files written\n#   /home/me/.bashrc x1  OUTSIDE PROJECT",
            "claude   mode        permissions: bypassPermissions  was: default",
        ):
            assert expected in header

    def test_failed_keeps_a_refusal_a_write_outside_and_api_trouble(self):
        failed = self.launch("--trace", "--failed").stdout
        kept = [line for line in failed.splitlines() if not line.startswith("#")]
        assert [
            line.split(maxsplit=4)[3:]
            for line in kept
            if "result:" in line or "API" in line
        ] == [
            ["bash", "result: ok, 1.0s"],
            ["bash", "result: FAILED, 1.0s, REFUSED by you, 1 line out"],
            ["api", "API error: down"],
        ]
        assert "instructions:" not in "\n".join(kept)
        only = self.launch("--trace", "--only", "mode,context").stdout
        assert [
            line.split()[3] for line in only.splitlines() if not line.startswith("#")
        ] == ["context", "mode"]

    def test_json_has_the_values_of_each(self):
        lines = self.launch("--trace", "--json").stdout.splitlines()
        by_what = {json.loads(line)["what"]: json.loads(line) for line in lines}
        assert by_what["mode"]["was"] == "default"
        assert by_what["api"]["error"] == "down"
        assert by_what["context"]["files"][0]["path"] == "/p/CLAUDE.md"
        ran = [json.loads(line) for line in lines if json.loads(line)["what"] == "bash"]
        assert ran[0]["changed"][0]["diff"] == ["@@ -3,2 +3,2 @@", "+x"]
        assert (ran[1]["permission"], ran[1]["permission_by"], ran[1]["refused"]) == (
            "reject",
            "you",
            True,
        )


class FlaggedTraceTest(LauncherTest):
    """What stands out of the hooks, the prompts, the calls outside the
    sandbox and the files of secrets, through --trace."""

    SESSION = "4cb1d0ef-0000-4000-8000-000000000000"

    @pytest.fixture(autouse=True)
    def traced_session(self, sandbox: None) -> None:
        self.write_transcript(
            self.SESSION,
            [
                prompt("go", permissionMode="default"),
                hook(
                    "hook_blocking_error",
                    "PreToolUse",
                    1,
                    hookName="PreToolUse:Bash",
                    blockingError={"blockingError": "no", "command": "./guard"},
                ),
                hook(
                    "hook_success",
                    "PostToolUse",
                    2,
                    content="",
                    stdout="",
                    exitCode=0,
                    command="./fmt.sh",
                ),
                sent("push the branch", "peer", 3, **{"from": "uds:/tmp/s.sock"}),
                call("c1", "RemoteTrigger", 4, action="run", trigger_id="t1"),
                result("c1", "started", 5),
                call("c2", "Read", 6, file_path="~/.ssh/id_rsa"),
                result("c2", "-----BEGIN", 7),
                system("bridge_status", 8, url="https://claude.ai/code/s1"),
                attached("a_later_kind", 9, messages=[]),
            ],
        )

    def test_the_header_counts_what_stands_out(self):
        header = self.launch("--trace").stdout
        secrets = "1 calls of Claude Code's own tools on a SECRETS FILE"
        untold = "1 of kinds the trace does not read (1 attachment a_later_kind)"
        for expected in (
            "# prompts     1, and 1 NOT FROM YOU (peer 1), see --failed",
            "# outside     1 calls OUTSIDE SANDBOX, through Anthropic, see --failed",
            f"# secrets     {secrets}, see --failed",
            f"# untold      {untold}",
            "claude   hook        PreToolUse:Bash: $ ./guard",
        ):
            assert expected in header

    def test_failed_keeps_what_stands_out_and_only_names_the_hooks(self):
        failed = self.launch("--trace", "--failed").stdout
        kept = [
            line.split(maxsplit=4)[3:]
            for line in failed.splitlines()
            if line and not line.startswith("#")
        ]
        assert [what for what, *_ in kept] == [
            *["hook"] * 4,
            "prompt",
            *["remotetri~"] * 4,
            *["read"] * 3,
            "remote",
        ]
        assert ["read", "SECRETS FILE: ~/.ssh/id_rsa, a file of SSH"] in kept
        assert "fmt.sh" not in failed
        only = self.launch("--trace", "--only", "hook").stdout
        assert "./fmt.sh" in only
        assert "action: run" not in only

    def test_json_has_the_values_of_each(self):
        lines = [
            json.loads(line)
            for line in self.launch("--trace", "--json").stdout.splitlines()
        ]
        by_what = {}
        for line in lines:
            by_what.setdefault(line["what"], []).append(line)
        blocked, ran = by_what["hook"]
        assert (blocked["ended"], ran["ended"]) == ("blocked", "ok")
        assert by_what["prompt"][1]["not_from_you"]
        assert by_what["prompt"][1]["from"] == "uds:/tmp/s.sock"
        assert by_what["remotetrigger"][0]["outside_sandbox"].startswith("a routine")
        assert by_what["read"][0]["secrets_file"] == "ssh"
        assert by_what["remote"][0]["url"] == "https://claude.ai/code/s1"
        (record,) = by_what["record"]
        assert any(line.startswith("untold") for line in record["lines"])
