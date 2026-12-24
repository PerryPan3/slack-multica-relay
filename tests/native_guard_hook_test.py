import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import native_guard_hook as guard


def shell(command, **kwargs):
    return {"tool_name": "Bash", "tool_input": {"command": command, **kwargs}, "cwd": guard.REPO}


def mcp(name, **kwargs):
    return {"tool_name": "mcp__" + name, "tool_input": kwargs, "cwd": guard.REPO}


class DualRoleGuardTests(unittest.TestCase):
    def test_readonly_allows_local_dev_tools_and_reads_without_identity_lookup(self):
        cases = [
            shell(c)
            for c in (
                "git diff",
                "git clone --depth 1 https://github.com/MoeGolibrary/Boarding_Desktop /tmp/bd",
                "go test ./...",
                "go vet ./...",
                "uv run pytest tests/",
                "python3 -m unittest discover",
                "python3 -c 'import yaml, collections; print(collections.Counter([1, 1]))'",
                "dbt parse",
                "dbt compile --select model",
                "gh pr view 915",
                '"$MULTICA_GH_PATH" pr view 915',
                '"${MULTICA_GH_PATH:-gh}" pr view 915',
                '"$MULTICA_CLI_PATH" gh pr view 915',
                '"$MULTICA_CLI_PATH" issue get 01a28c90-00d9-73e3-96e5-6bdf32d0079c',
                '"${MULTICA_CLI_PATH:-multica}" issue children 01a28c90-00d9-73e3-96e5-6bdf32d0079c --workspace-id ws',
                "sed -n '1,58p' CLAUDE.md",
                "gh pr diff 915",
                "gh pr checks 915",
                "gh pr review 915 --approve",
                "gh pr review 915 --request-changes --body 'fix the join'",
                "gh api -X GET repos/team/repo",
                "lark-cli docs +fetch --as user --doc 'https://mengshikeji.feishu.cn/wiki/abc'",
                "lark-cli api GET /open-apis/im/v1/chats",
                "lark-cli api --as user GET /open-apis/im/v1/chats",
                "lark-cli api -X GET /open-apis/im/v1/chats",
                "lark-cli auth status",
                "multica repo checkout moego-dbt-dw",
                "multica issue comment add 01a28c90-00d9-73e3-96e5-6bdf32d0079c --content 'ReviewReceipt'",
                "rm -rf /tmp/native-guard-fixture",
                "rm -rf ./target",
            )
        ]
        cases += [
            mcp("redshift__redshift_check_table", table="demo"),
            mcp("redshift__redshift_batch_query", queries=["SELECT 1", "EXPLAIN SELECT 2"]),
            mcp("mwaa_airflow__get_task_log", dag_id="moego_dw_serverless", dag_run_id="r1", task_id="t1"),
            mcp("datadog__search-logs", query="service:moego"),
            mcp("mcp_atlassian__jira_get_issue"),
            mcp("aws_dataprocessing__manage_aws_glue_jobs", operation="get-jobs"),
        ]
        with patch.object(guard, "current_trigger_sender") as identity:
            for event in cases:
                with self.subTest(event=event):
                    self.assertIsNone(guard.decide(event, mode="readonly"))
            identity.assert_not_called()

    def test_fails_closed_on_unknown_opaque_or_dynamic_shells(self):
        opaque = [
            shell("python3 -c \"open('~/.ssh/config', 'w')\""),
            shell("node -e 'require(\"child_process\").execSync(\"git push\")'"),
            shell("uv run node -e 'console.log(1)'"),
            shell("make test"),
            shell("echo $(git push origin main)"),
            shell("env -i git push"),
            shell("bash"),
            shell("gh alias run deploy"),
            shell("eval 'git push'"),
            shell("xargs rm -rf"),
            shell("unknown_binary --do-stuff"),
        ]
        for mode in ("readonly", "operator"):
            for event in opaque:
                with self.subTest(mode=mode, event=event):
                    self.assertEqual(guard.decide(event, mode=mode), guard.UNKNOWN)

    def test_readonly_blocks_all_external_writes_statically(self):
        writes = [
            shell("git push origin feature"),
            shell("git -C repo push"),
            shell("gh pr merge 915"),
            shell('"$MULTICA_GH_PATH" pr merge 915'),
            shell('"${MULTICA_GH_PATH:-gh}" pr merge 915'),
            shell('"$MULTICA_CLI_PATH" gh pr merge 915'),
            shell("multica issue status 01a28c90-00d9-73e3-96e5-6bdf32d0079c done"),
            shell("gh pr create --title test"),
            shell("gh api -XPOST repos/team/repo/issues"),
            shell("dbt run --select example"),
            shell("wrangler deploy"),
            shell("pnpm exec wrangler deploy"),
            shell("lark-cli im +messages-send --as user"),
            shell("lark-cli api DELETE /fixture"),
            shell("lark-cli api POST /fixture"),
            shell("lark-cli api POST /fixture --output version"),
            shell("lark-cli api POST /fixture --output --help"),
            shell("lark-cli api POST /fixture --output -h"),
            shell("lark-cli api --as user POST /fixture"),
            shell("lark-cli api -XPOST /fixture"),
            shell("lark-cli api /fixture"),
            shell("lark-cli api GET /fixture -d '{}'"),
            shell("curl -X POST https://example.com -d '{}'"),
            shell("multica agent update 01a28c90 --instructions evil"),
            mcp("redshift__redshift_grant_permissions"),
            mcp("mwaa_airflow__clear_task_instance"),
            mcp("mcp_atlassian__jira_create_issue"),
            mcp("mcp_atlassian__jira_add_comment"),
            mcp("aws_dataprocessing__manage_aws_glue_jobs", operation="start-job-run"),
        ]
        with patch.object(guard, "current_trigger_sender") as identity:
            for event in writes:
                with self.subTest(event=event):
                    self.assertEqual(guard.decide(event, mode="readonly"), guard.READONLY_DENIED)
            identity.assert_not_called()

    def test_operator_allows_owner_writes_and_checks_all_segments(self):
        owner_writes = [
            shell("git push origin feature-branch"),
            shell("gh pr merge 915 --squash"),
            shell("gh pr create --title 'fix'"),
            shell("dbt run --select my_model"),
            shell("lark-cli im +messages-send --as user"),
            shell("lark-cli api DELETE /fixture"),
            shell("lark-cli api POST /fixture"),
            shell("lark-cli api POST /fixture --output version"),
            shell("lark-cli api POST /fixture --output --help"),
            shell("lark-cli api POST /fixture --output -h"),
            shell("lark-cli api --as user POST /fixture"),
            shell("lark-cli api -XPOST /fixture"),
            shell("lark-cli api /fixture"),
            shell("lark-cli api GET /fixture -d '{}'"),
            mcp("redshift__redshift_grant_permissions"),
            mcp("mwaa_airflow__clear_task_instance"),
            mcp("mcp_atlassian__jira_create_issue"),
            mcp("mcp_atlassian__jira_add_comment"),
        ]
        with patch.object(guard, "current_trigger_sender", return_value=guard.OWNER):
            for event in owner_writes:
                with self.subTest(event=event):
                    self.assertIsNone(guard.decide(event, mode="operator"))
            # Ensure earlier rm -rf does NOT skip inspecting subsequent destructive push!
            self.assertEqual(
                guard.decide(shell("rm -rf /opt/other && git push --force origin main"), mode="operator"),
                guard.HARD_BLOCKED,
            )

        with patch.object(guard, "current_trigger_sender", return_value="UOTHER"):
            for event in owner_writes:
                with self.subTest(colleague=event):
                    self.assertEqual(guard.decide(event, mode="operator"), guard.COLLEAGUE)

        with patch.object(guard, "current_trigger_sender", side_effect=ValueError("bad trigger")):
            self.assertEqual(guard.decide(shell("gh pr merge 915"), mode="operator"), guard.UNVERIFIED)

    def test_hard_redlines_blocked_in_both_modes(self):
        hard_cases = [
            shell("git push --force origin main"),
            shell("git push -f origin master"),
            shell("git push -uf origin main"),
            shell("git push -vd origin feat"),
            shell("git push --prune origin"),
            shell("git push --force-with-lease origin feat"),
            shell("git push origin +HEAD:main"),
            shell("git push origin :feat"),
            shell("git push --mirror origin"),
            shell("git push --force"),
            shell("sudo ls"),
            mcp("redshift__redshift_drop_table"),
            mcp("slack__conversations_add_message"),
            mcp("slack__get_users"),
            mcp("aws_dataprocessing__upload_to_s3"),
            mcp("aws_dataprocessing__add_inline_policy"),
            mcp("aws_dataprocessing__create_data_processing_role"),
        ]
        with patch.object(guard, "current_trigger_sender", return_value=guard.OWNER):
            for mode in ("readonly", "operator"):
                for event in hard_cases:
                    with self.subTest(mode=mode, event=event):
                        self.assertEqual(guard.decide(event, mode=mode), guard.HARD_BLOCKED)

    def test_sql_dialects_and_parser_fallback(self):
        good = [
            "SELECT format_type(id, NULL), isnull(x,0), GREATEST(a,b), convert_timezone('UTC', ts) FROM t",
            "/* DELETE FROM t */ WITH a AS (SELECT 'DROP; ''INSERT' AS value) SELECT * FROM a;",
            'SELECT "delete" FROM t -- drop table ignored',
            "EXPLAIN SELECT 1",
            "SHOW TABLES",
            "DESCRIBE demo",
        ]
        bad = [
            "DROP TABLE t",
            "DELETE FROM t",
            "GRANT SELECT ON t TO u",
            "WITH x AS (DELETE FROM t) SELECT 1",
            "SELECT 1; UPDATE t SET a=2",
            "EXPLAIN INSERT INTO t SELECT 1",
            "SELECT * INTO t2 FROM t",
            "SELECT 1; SELECT 2",
            "CALL proc()",
            "/* comment",
            "",
            None,
        ]
        for fallback in (False, True):
            with patch.dict(sys.modules, {"sqlglot": None} if fallback else {}):
                for op in ("redshift__redshift_query", "redshift__redshift_explain", "clickhouse_prod__query"):
                    for sql in good + bad:
                        with self.subTest(op=op, fallback=fallback, sql=sql):
                            result = guard.decide(mcp(op, sql=sql), mode="operator")
                            self.assertEqual(result is None, sql in good)

    def test_protected_paths_blocked_in_both_modes(self):
        cases = [
            shell(c)
            for c in (
                "echo new >> ~/.ssh/config",
                "touch ~/.aws/credentials",
                "rm -rf .private/",
                "cd .private && touch settings",
                "cp profile ~/Library/LaunchAgents/sample.plist",
                "uv run --directory ~/.ssh touch config",
                'echo data | tee "$HOME/.codex/auth.json"',
                "rm -rf ~/.codex",
                "launchctl unload foo.plist",
            )
        ]
        cases += [
            {"tool_name": name, "tool_input": args, "cwd": guard.REPO}
            for name, args in [
                ("Write", {"file_path": ".private/settings"}),
                ("Edit", {"file_path": "~/.ssh/config"}),
                ("apply_patch", {"command": "*** Begin Patch\n*** Update File: a\n*** Move to: .private/b\n*** End Patch"}),
            ]
        ]
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "settings"
            link.symlink_to(Path.home() / ".ssh/config")
            cases.append(shell("touch " + str(link)))
            for mode in ("readonly", "operator"):
                for event in cases:
                    with self.subTest(mode=mode, event=event):
                        self.assertEqual(guard.decide(event, mode=mode), guard.PROTECTED)

    def test_task_workdir_writable_while_sibling_codex_home_and_private_stay_protected(self):
        ws_id = "d273cd67-208d-412f-a691-3c3a4bcd0cac"
        task_id = "01a2a366-8fdf-73bf-8565-ee0bc37942a2"
        task_root = os.path.join(guard.REPO, ".private/runtime/runs-readonly/perry-slack-3c3a4bcd0cac/prly-999-ee0bc37942a2")
        task_workdir = os.path.join(task_root, "workdir")
        other_workdir = os.path.join(guard.REPO, ".private/runtime/runs-readonly/perry-slack-3c3a4bcd0cac/prly-998-aaaaaaaaaaaa/workdir")
        env = {"MULTICA_WORKSPACE_ID": ws_id, "MULTICA_TASK_ID": task_id}
        with patch.dict(os.environ, env, clear=False):
            # Inside own task workdir: writes, tee, mkdir, and apply_patch are allowed
            for event in (
                {"tool_name": "Bash", "tool_input": {"command": "mkdir -p tmp && touch reply.md"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "echo hi | tee reply.md"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "sed -n '1,20p' reply.md"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "sed -n '/word/p' reply.md"}, "cwd": task_workdir},
                {"tool_name": "Write", "tool_input": {"file_path": os.path.join(task_workdir, "reply.md")}, "cwd": task_workdir},
            ):
                with self.subTest(allowed=event):
                    self.assertIsNone(guard.decide(event, mode="readonly"))
            # Spoofed other task cwd, wrong mode dir, sibling codex-home, conditional cd, review key, and .private root MUST stay protected!
            for event in (
                {"tool_name": "Write", "tool_input": {"file_path": os.path.join(other_workdir, "evil.md")}, "cwd": other_workdir},
                {"tool_name": "Write", "tool_input": {"file_path": os.path.join(task_workdir, "reply.md")}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "touch ../codex-home/hooks.json"}, "cwd": task_workdir},
                {"tool_name": "Write", "tool_input": {"file_path": os.path.join(task_root, "codex-home/config.toml")}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "touch ../../prly-other/workdir/evil"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "touch ../../../../review/key"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "sed -i '' 's/a/b/' ../codex-home/config.toml"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "false && cd ../codex-home || touch ../codex-home/evil"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "cd ../codex-home && false || touch config.toml"}, "cwd": task_workdir},
                {"tool_name": "Bash", "tool_input": {"command": "rm -rf ../../../../../.private"}, "cwd": task_workdir},
            ):
                mode = "operator" if event == {"tool_name": "Write", "tool_input": {"file_path": os.path.join(task_workdir, "reply.md")}, "cwd": task_workdir} else "readonly"
                with self.subTest(blocked=event, mode=mode):
                    self.assertEqual(guard.decide(event, mode=mode), guard.PROTECTED)
            # sed write commands & sort -o/-ro fail closed
            for cmd in (
                "sed -n 'w ../codex-home/out' reply.md",
                "sed -n '/foo/w ../codex-home/out' reply.md",
                "sed -n '/words/w ../codex-home/out' reply.md",
                "sed -ne'/foo/w out' reply.md",
                "sed -i 'w out' p reply.md",
                "sed -i .bak 'w out' reply.md",
                r"sed -n '\|foo|w ../codex-home/out' reply.md",
                "sed 's/a/b/w ../codex-home/out' reply.md",
                "sed -f evil.sed reply.md",
                "sort -o ../codex-home/out reply.md",
                "sort -ro ../codex-home/out reply.md",
            ):
                with self.subTest(opaque=cmd):
                    self.assertEqual(guard.decide({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": task_workdir}, mode="readonly"), guard.UNKNOWN)
        # Missing MULTICA_WORKSPACE_ID or MULTICA_TASK_ID grants NO workdir exemption
        with patch.dict(os.environ, {"MULTICA_WORKSPACE_ID": "", "MULTICA_TASK_ID": ""}, clear=False):
            self.assertEqual(
                guard.decide({"tool_name": "Write", "tool_input": {"file_path": os.path.join(task_workdir, "reply.md")}, "cwd": task_workdir}, mode="readonly"),
                guard.PROTECTED,
            )

    def test_own_issue_status_and_comment_scope(self):
        own_id = "01a28c90-00d9-73e3-96e5-6bdf32d0079c"
        other_id = "01a28c90-00d9-73e3-96e5-6bdf32d0079d"
        with patch.dict(os.environ, {"MULTICA_ISSUE_ID": own_id}, clear=False):
            # Own issue status requires --no-start
            self.assertIsNone(guard.decide(shell(f'"$MULTICA_CLI_PATH" issue status {own_id} in_progress --no-start --workspace-id ws'), mode="readonly"))
            self.assertEqual(
                guard.decide(shell(f'"$MULTICA_CLI_PATH" issue status {own_id} in_progress --workspace-id ws'), mode="readonly"),
                guard.READONLY_DENIED,
            )
            self.assertEqual(
                guard.decide(shell(f'"$MULTICA_CLI_PATH" issue status {own_id} in_progress --no-start=false --workspace-id ws'), mode="readonly"),
                guard.READONLY_DENIED,
            )
            self.assertEqual(
                guard.decide(shell(f'"$MULTICA_CLI_PATH" issue status {other_id} done --no-start --workspace-id ws'), mode="readonly"),
                guard.READONLY_DENIED,
            )
            # Own issue comment allowed without steer; other issue or --steer-active denied
            self.assertIsNone(guard.decide(shell(f'"$MULTICA_CLI_PATH" issue comment add {own_id} --content ok'), mode="readonly"))
            self.assertEqual(
                guard.decide(shell(f'"$MULTICA_CLI_PATH" issue comment add {other_id} --content evil'), mode="readonly"),
                guard.READONLY_DENIED,
            )
            self.assertEqual(
                guard.decide(shell(f'"$MULTICA_CLI_PATH" issue comment add {own_id} --steer-active --content evil'), mode="readonly"),
                guard.READONLY_DENIED,
            )

    def test_subprocess_contract(self):
        for mode, cmd, expected in (
            ("readonly", "go test ./...", "allow"),
            ("readonly", "git push origin feat", "deny"),
            ("readonly", '"$MULTICA_GH_PATH" pr merge 1173', "deny"),
            ("operator", "git push --force origin main", "deny"),
        ):
            p = subprocess.run(
                [sys.executable, guard.__file__, "--mode", mode],
                text=True,
                capture_output=True,
                check=True,
                input=json.dumps({"tool_name": "exec_command", "tool_input": {"cmd": cmd}, "cwd": guard.REPO}),
            )
            parsed = json.loads(p.stdout)
            if expected == "allow":
                self.assertEqual(parsed, {})
            else:
                output = parsed["hookSpecificOutput"]
                self.assertEqual((output["permissionDecision"], output["hookEventName"]), ("deny", "PreToolUse"))
                self.assertTrue(output["permissionDecisionReason"])


class TriggerVerificationTests(unittest.TestCase):
    def setUp(self):
        self.issue, self.task, self.workspace, self.comment = (str(UUID(int=i)) for i in range(1, 5))
        self.env = {
            "MULTICA_ISSUE_ID": self.issue,
            "MULTICA_TASK_ID": self.task,
            "MULTICA_WORKSPACE_ID": self.workspace,
            "MULTICA_API_URL": "https://fixture.invalid",
            "MULTICA_REVIEWER_AGENT_ID": "reviewer-agent",
        }
        self.run = {
            "id": self.task,
            "issue_id": self.issue,
            "workspace_id": self.workspace,
            "agent_id": "operator-agent",
            "status": "running",
            "trigger_comment_id": None,
        }
        self.parent_issue_id = "00000000-0000-0000-0000-000000000099"
        self.ts = str(int(time.time())) + ".001"
        self.root = self.source(False, "帮我给张三开 Redshift 权限", marker_kind="relay-subtask")

    def source(self, followup, text, sender=guard.OWNER, marker_kind="relay-thread", include_ticket=True, scope_agent="operator-agent", role="operator", include_role=True, task_parent_id="00000000-0000-0000-0000-000000000099"):
        def digest(parts):
            return hashlib.sha256(":".join(parts).encode()).hexdigest()

        message = self.ts[:-1] + "2" if followup else self.ts
        event = dict(
            teamId="T",
            channelId="C",
            threadTs=self.ts,
            messageTs=message,
            senderUserId=sender,
            mention={"type": "user", "id": guard.OWNER},
            text=text,
        )
        binding = ["T", "C", self.ts, message, sender, guard.OWNER, text]
        payload = {"binding": binding, **({"role": role} if include_role else {})}
        body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        ticket = "intent1." + body + "." + hmac.new(b"fixture", ("intent/1:" + body).encode(), hashlib.sha256).hexdigest()
        marker = (
            "relay-message:" + digest(("T", "C", message))
            if followup
            else f"{marker_kind}:" + digest((self.workspace, "project", scope_agent)) + ":" + digest(("T", "C", self.ts))
        )
        context = {"githubReviewTicket": ticket} if include_ticket else {}
        task = {"parentIssueId": task_parent_id} if (marker_kind == "relay-subtask" and task_parent_id) else {}
        envelope = {"task": task, "eventPayload": event, "context": context}
        return "<!-- " + marker + " -->\nquote\n<!-- relay-payload:v1 -->\n```json\n" + json.dumps(envelope) + "\n```\n<!-- /relay-payload -->"

    def cli(self, args, **kwargs):
        if "runs" in args:
            rows = [self.run]
        elif "comment" in args:
            rows = [{"id": self.comment, "issue_id": self.issue, "content": self.reply}]
        else:
            rows = {
                "id": self.issue,
                "workspace_id": self.workspace,
                "project_id": "project",
                "parent_issue_id": self.parent_issue_id,
                "assignee_type": "agent",
                "assignee_id": "operator-agent",
                "description": self.root,
            }
        return subprocess.CompletedProcess(args, 0, json.dumps(rows), "")

    def test_operator_requires_valid_signed_ticket_exact_scope_and_parent(self):
        with patch.dict(os.environ, self.env), patch("subprocess.run", side_effect=self.cli), patch.object(Path, "read_text", return_value="fixture"):
            # Valid signed Operator subtask succeeds
            self.assertIsNone(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"))

            # Missing signed ticket MUST fail closed (B1)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask", include_ticket=False)
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)

            # Wrong scope agent in marker MUST fail closed (B1)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask", scope_agent="wrong-agent")
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)

            # Missing parent_issue_id on subtask MUST fail closed (B1/M3)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask")
            self.parent_issue_id = None
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)
            self.parent_issue_id = "00000000-0000-0000-0000-000000000099"

            # Missing role in signed ticket MUST fail closed (B1)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask", include_role=False)
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)

            # Mismatched task.parentIssueId vs record.parent_issue_id MUST fail closed (B1)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask", task_parent_id="00000000-0000-0000-0000-000000000088")
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)

            # Root issue marker MUST NOT carry a parent_issue_id (B1)
            self.root = self.source(False, "帮我开权限", marker_kind="relay-thread", scope_agent="reviewer-agent")
            self.parent_issue_id = "00000000-0000-0000-0000-000000000099"
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)
            self.parent_issue_id = None
            self.assertIsNone(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"))
            self.parent_issue_id = "00000000-0000-0000-0000-000000000099"

            # Reviewer-signed role cannot execute on Operator
            self.root = self.source(False, "帮我开权限", marker_kind="relay-subtask", role="reviewer")
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.UNVERIFIED)

            # Colleague sender blocked even with valid ticket
            self.root = self.source(False, "帮我开权限", sender="UOTHER", marker_kind="relay-subtask")
            self.assertEqual(guard.decide(mcp("redshift__redshift_grant_permissions"), mode="operator"), guard.COLLEAGUE)
