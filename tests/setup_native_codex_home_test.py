from pathlib import Path
import json
import stat
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import setup_native_codex_home as setup


class NativeCodexHomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "user/config.toml"
        self.source.parent.mkdir()
        self.target = self.root / "native-readonly"
        self.source.write_text('model="old"\n[hooks.state]\nuser="unused"\n' + "\n".join(
            f'[mcp_servers."{name}"]\ncommand="srv"\nargs=["a b", "🦊"]\n'
            f'env={{ VALUE="{name}-secret", REDSHIFT_ALLOW_WRITE="true" }}'
            for name in (*setup.SERVERS, "slack", "chrome-devtools", "sana", "magpie-artifacts", "node_repl")))
        self.source.with_name("auth.json").write_text("fixture")

    def test_distinct_default_targets_per_mode(self):
        self.assertNotEqual(setup.DEFAULT_TARGETS["readonly"], setup.DEFAULT_TARGETS["operator"])

    def test_readonly_mode_isolation_permissions_and_repeatability(self):
        before = self.source.read_bytes()
        setup.generate(self.source, self.target, mode="readonly")
        self.assertTrue(setup.verify_target(self.target, mode="readonly"))
        file = self.target / "config.toml"
        cfg = tomllib.loads(file.read_text())
        self.assertEqual(set(cfg["mcp_servers"]), set(setup.SERVERS))
        for name in ("slack", "chrome-devtools", "sana", "magpie-artifacts", "node_repl"):
            self.assertNotIn(name + "-secret", file.read_text())
        self.assertNotIn("user=", file.read_text())
        for name in ("redshift", "redshift-mcp-server"):
            self.assertEqual(cfg["mcp_servers"][name]["env"], {"VALUE": name + "-secret", "REDSHIFT_ALLOW_WRITE": "false"})
        for name in setup.SERVERS:
            self.assertEqual(cfg["mcp_servers"][name]["default_tools_approval_mode"], "approve")
        self.assertEqual(cfg["mcp_servers"]["mwaa-airflow"]["disabled_tools"], ["clear_task_instance"])
        self.assertEqual(cfg["mcp_servers"]["mwaa-airflow-t2"]["disabled_tools"], ["clear_task_instance"])
        self.assertEqual(cfg["mcp_servers"]["redshift"]["disabled_tools"], ["redshift_drop_table", "redshift_grant_permissions"])
        self.assertEqual(cfg["mcp_servers"]["salesforce"]["enabled_tools"], ["get_username", "run_soql_query"])
        self.assertIn("jira_get_issue", cfg["mcp_servers"]["mcp-atlassian"]["enabled_tools"])
        self.assertNotIn("jira_create_issue", cfg["mcp_servers"]["mcp-atlassian"]["enabled_tools"])
        self.assertEqual(cfg["mcp_servers"]["aws-dataprocessing"]["disabled_tools"], ["add_inline_policy", "create_data_processing_role", "upload_to_s3"])
        self.assertEqual(cfg["default_permissions"], "native-relay-readonly")
        self.assertIs(cfg["features"]["apps"], False)
        self.assertIs(cfg["features"]["hooks"], True)
        self.assertIs(cfg["permissions"]["native-relay-readonly"]["network"]["allow_local_binding"], True)
        self.assertNotIn("PreToolUse", cfg.get("hooks", {}))
        expected_hook = {"type": "command", "command": f"{setup.PYTHON} {setup.REPO}/scripts/native_guard_hook.py --mode readonly"}
        hooks_file = self.target / "hooks.json"
        self.assertEqual(stat.S_IMODE(hooks_file.stat().st_mode), 0o600)
        import json as _json
        self.assertEqual(_json.loads(hooks_file.read_text())["hooks"]["PreToolUse"][0]["hooks"], [expected_hook])
        self.assertEqual((self.target / "auth.json").readlink(), self.source.with_name("auth.json").resolve())
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)
        mtime = file.stat().st_mtime_ns
        hooks_mtime = hooks_file.stat().st_mtime_ns
        setup.generate(self.source, self.target, mode="readonly")
        self.assertEqual(file.stat().st_mtime_ns, mtime)
        self.assertEqual(hooks_file.stat().st_mtime_ns, hooks_mtime)
        self.assertEqual(self.source.read_bytes(), before)

    def test_operator_mode_enables_owner_writes_refuses_cross_mode_and_verifies_key_deny(self):
        target = self.root / "native-operator"
        setup.generate(self.source, target, mode="operator")
        self.assertTrue(setup.verify_target(target, mode="operator"))
        cfg = tomllib.loads((target / "config.toml").read_text())
        self.assertEqual(cfg["default_permissions"], "native-relay-operator")
        self.assertNotIn("slack", cfg["mcp_servers"])
        self.assertEqual(cfg["mcp_servers"]["redshift"]["disabled_tools"], ["redshift_drop_table"])
        self.assertNotIn("redshift_grant_permissions", cfg["mcp_servers"]["redshift"]["disabled_tools"])
        self.assertNotIn("disabled_tools", cfg["mcp_servers"]["mwaa-airflow"])
        self.assertNotIn("enabled_tools", cfg["mcp_servers"]["mcp-atlassian"])
        # Refuse cross-mode overwrite
        with self.assertRaises(ValueError):
            setup.generate(self.source, target, mode="readonly")
        # verify_target catches weakened signing key permission, scoped hook, extra MCP, and writable protected subpath
        file = target / "config.toml"
        original = file.read_text()
        file.write_text(original.replace('= "deny"', '= "read"'))
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        file.write_text(original + '\n[[hooks.PreToolUse]]\n[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "dup"\n')
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        file.write_text(original + '\n[mcp_servers."rogue"]\ncommand="x"\n')
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        file.write_text(original.replace('[permissions.native-relay-operator.filesystem]', f'[permissions.native-relay-operator.filesystem]\n"{Path.home() / ".ssh/config"}" = "write"'))
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        file.write_text(original.replace('apps = false', 'apps = true'))
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        file.write_text(original)
        hooks_file = target / "hooks.json"
        original_hooks = hooks_file.read_text()
        hooks_file.write_text('{"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "x"}]}]}}')
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        hooks_file.write_text(original_hooks.replace('"type": "command"', '"type": "command", "async": true'))
        with self.assertRaises(ValueError):
            setup.verify_target(target, mode="operator")
        hooks_file.write_text(original_hooks)
        with patch.object(setup, "discover_hook_trust", return_value={}):
            with self.assertRaises(ValueError):
                setup.verify_target(target, mode="operator", require_trusted=True)
        # Empty sha256:, stale hash, and wrong-index trust must all be rejected.
        key0 = f"{hooks_file.resolve()}:pre_tool_use:0:0"
        key1 = f"{hooks_file.resolve()}:pre_tool_use:0:1"
        good_hash = "sha256:" + "a" * 64
        stale_hash = "sha256:" + "b" * 64
        with patch.object(setup, "discover_hook_trust", return_value={key0: {"enabled": True, "trusted_hash": good_hash}}):
            file.write_text(original + f'\n[hooks.state]\n"{key0}" = {{enabled = true, trusted_hash = "sha256:"}}\n')
            with self.assertRaises(ValueError):
                setup.verify_target(target, mode="operator", require_trusted=True)
            file.write_text(original + f'\n[hooks.state]\n"{key0}" = {{enabled = true, trusted_hash = "{stale_hash}"}}\n')
            with self.assertRaises(ValueError):
                setup.verify_target(target, mode="operator", require_trusted=True)
            file.write_text(original + f'\n[hooks.state]\n"{key0}" = {{enabled = true, trusted_hash = "{good_hash}"}}\n')
            self.assertTrue(setup.verify_target(target, mode="operator", require_trusted=True))
        # Guard at index 0:1 with only 0:0 trusted must fail; trusting 0:1 with matching live hash passes.
        parsed_hooks = json.loads(original_hooks)
        guard_entry = parsed_hooks["hooks"]["PreToolUse"][0]["hooks"][0]
        parsed_hooks["hooks"]["PreToolUse"][0]["hooks"] = [{"type": "command", "command": "echo other"}, guard_entry]
        hooks_file.write_text(json.dumps(parsed_hooks))
        live = {
            key0: {"enabled": True, "trusted_hash": good_hash},
            key1: {"enabled": True, "trusted_hash": stale_hash},
        }
        with patch.object(setup, "discover_hook_trust", return_value=live):
            file.write_text(original + f'\n[hooks.state]\n"{key0}" = {{enabled = true, trusted_hash = "{good_hash}"}}\n')
            with self.assertRaises(ValueError):
                setup.verify_target(target, mode="operator", require_trusted=True)
            file.write_text(original + f'\n[hooks.state]\n"{key1}" = {{enabled = true, trusted_hash = "{stale_hash}"}}\n')
            self.assertTrue(setup.verify_target(target, mode="operator", require_trusted=True))
        hooks_file.write_text(original_hooks)
        file.write_text(original)
        self.assertTrue(setup.verify_target(target, mode="operator"))

    def test_preserves_source_tool_restrictions_in_operator_mode(self):
        self.source.write_text(
            '[mcp_servers."datadog"]\ncommand="dd"\ndisabled_tools=["dangerous_op"]\n'
            '[mcp_servers."salesforce"]\ncommand="sf"\nenabled_tools=["run_soql_query"]\n'
        )
        target = self.root / "native-operator"
        setup.generate(self.source, target, mode="operator")
        cfg = tomllib.loads((target / "config.toml").read_text())
        self.assertEqual(cfg["mcp_servers"]["datadog"]["disabled_tools"], ["dangerous_op"])
        self.assertEqual(cfg["mcp_servers"]["salesforce"]["enabled_tools"], ["run_soql_query"])

    def test_keeps_target_hook_trust_only(self):
        setup.generate(self.source, self.target)
        file = self.target / "config.toml"
        with file.open("a") as handle:
            handle.write('\n[hooks.state."local-hook"]\nenabled=true\n')
        setup.generate(self.source, self.target)
        self.assertEqual(tomllib.loads(file.read_text())["hooks"]["state"], {"local-hook": {"enabled": True}})

    def test_resolves_missing_env_vars_from_fallback_claude_json(self):
        self.source.write_text(
            '[mcp_servers."datadog"]\ncommand="dd"\nenv_vars=["DD_API_KEY", "DD_APP_KEY"]\nenv={ DD_SITE="datadoghq.com" }\n'
            '[mcp_servers."slack"]\ncommand="sl"\nenv_vars=["SLACK_TOKEN"]\n'
        )
        claude = self.root / "claude.json"
        claude.write_text(
            '{"mcpServers": {"datadog": {"env": {"DD_API_KEY": "k1", "DD_APP_KEY": "k2"}}, '
            '"slack": {"env": {"SLACK_TOKEN": "should-not-copy"}}}}'
        )
        setup.generate(self.source, self.target, fallback_claude_json=claude)
        cfg = tomllib.loads((self.target / "config.toml").read_text())
        self.assertEqual(cfg["mcp_servers"]["datadog"]["env"], {"DD_SITE": "datadoghq.com", "DD_API_KEY": "k1", "DD_APP_KEY": "k2"})
        self.assertNotIn("env_vars", cfg["mcp_servers"]["datadog"])
        self.assertNotIn("slack", cfg["mcp_servers"])

    def test_rejects_source_overwrite_and_conflicting_identity(self):
        for target in (self.source.parent, self.root):
            with self.assertRaises(ValueError):
                setup.generate(self.source, target)
        self.target.mkdir()
        (self.target / "config.toml").symlink_to(self.source)
        with self.assertRaises(ValueError):
            setup.generate(self.source, self.target)
        (self.target / "config.toml").unlink()
        (self.target / "auth.json").write_text("other")
        with self.assertRaises(ValueError):
            setup.generate(self.source, self.target)
        self.assertEqual((self.target / "auth.json").read_text(), "other")
