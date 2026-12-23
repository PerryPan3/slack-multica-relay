#!/usr/bin/env python3
"""Generate isolated Multica Codex configurations for readonly/operator roles (Python 3.11+)."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import tomllib

REPO = Path(__file__).resolve().parents[1]
MODES = ("readonly", "operator")
DEFAULT_TARGETS = {
    "readonly": REPO / ".private/runtime/native-codex-home-readonly",
    "operator": REPO / ".private/runtime/native-codex-home-operator",
}
DEFAULT_TARGET = DEFAULT_TARGETS["readonly"]
PYTHON = Path("/Users/perrypan/dbt_dw/moego-dbt-dw/tools/moego-data-agent/.venv/bin/python")
SERVERS = (
    "redshift", "redshift-mcp-server", "mwaa-airflow", "mwaa-airflow-t2",
    "clickhouse-prod", "clickhouse-t2", "mcp-atlassian", "datadog",
    "salesforce", "aws-dataprocessing", "moego-data-agent",
)

# Readonly mode hides write MCP tools at load time while read-only tools run unattended.
READONLY_DISABLED_TOOLS = {
    "mwaa-airflow": ["clear_task_instance"],
    "mwaa-airflow-t2": ["clear_task_instance"],
    "redshift": ["redshift_drop_table", "redshift_grant_permissions"],
    "redshift-mcp-server": ["redshift_drop_table", "redshift_grant_permissions"],
    "aws-dataprocessing": ["add_inline_policy", "create_data_processing_role", "upload_to_s3"],
}

# Operator mode (private, owner-only) enables legitimate owner actions such as
# redshift_grant_permissions, Airflow clear_task_instance, and Jira/Confluence writes,
# while keeping irreversible destructive tools permanently disabled.
OPERATOR_DISABLED_TOOLS = {
    "redshift": ["redshift_drop_table"],
    "redshift-mcp-server": ["redshift_drop_table"],
    "aws-dataprocessing": ["add_inline_policy", "create_data_processing_role", "upload_to_s3"],
}

READONLY_ENABLED_TOOLS = {
    "salesforce": ["get_username", "run_soql_query"],
    "mcp-atlassian": [
        "confluence_check_content_permissions", "confluence_get_attachments", "confluence_get_comments",
        "confluence_get_inline_comments", "confluence_get_labels", "confluence_get_page",
        "confluence_get_page_children", "confluence_get_page_diff", "confluence_get_page_history",
        "confluence_get_page_images", "confluence_get_page_restrictions", "confluence_get_page_template",
        "confluence_get_page_views", "confluence_get_space_page_tree", "confluence_get_space_permissions",
        "confluence_list_page_templates", "confluence_search", "confluence_search_user",
        "jira_batch_get_changelogs", "jira_get_agile_boards", "jira_get_all_projects",
        "jira_get_board_issues", "jira_get_create_fields", "jira_get_cross_project_dependencies",
        "jira_get_field_options", "jira_get_issue", "jira_get_issue_dates",
        "jira_get_issue_development_info", "jira_get_issue_images", "jira_get_issue_proforma_forms",
        "jira_get_issue_sla", "jira_get_issue_watchers", "jira_get_issues_development_info",
        "jira_get_link_types", "jira_get_proforma_form_details", "jira_get_project_components",
        "jira_get_project_epic_hierarchy", "jira_get_project_fields", "jira_get_project_issue_types",
        "jira_get_project_issues", "jira_get_project_versions", "jira_get_queue_issues",
        "jira_get_request_type_fields", "jira_get_request_types", "jira_get_service_desk_for_project",
        "jira_get_service_desk_queues", "jira_get_sprint_issues", "jira_get_sprints_from_board",
        "jira_get_transitions", "jira_get_user_profile", "jira_get_worklog",
        "jira_search", "jira_search_assignable_users", "jira_search_fields", "jira_search_projects",
    ],
}

OPERATOR_ENABLED_TOOLS = {
    "salesforce": ["get_username", "run_soql_query"],
}

# Backward-compatible aliases for callers/tests inspecting readonly defaults.
SERVER_DISABLED_TOOLS = READONLY_DISABLED_TOOLS
SERVER_ENABLED_TOOLS = READONLY_ENABLED_TOOLS

ALLOWED_NETWORK_DOMAINS = (
    "github.com",
    "api.github.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
    "*.githubusercontent.com",
    "multica.devops.moego.dev",
    "*.moego.dev",
    "*.moego.pet",
    "open.feishu.cn",
    "*.feishu.cn",
    "open.larksuite.com",
    "*.larksuite.com",
    "*.larkoffice.com",
    "*.omniapp.co",
    "*.amazonaws.com",
    "*.atlassian.net",
    "*.datadoghq.com",
    "pypi.org",
    "files.pythonhosted.org",
    "registry.npmjs.org",
    "proxy.golang.org",
    "sum.golang.org",
)


def protected_paths():
    return (
        Path.home() / ".ssh",
        Path.home() / ".aws",
        Path.home() / ".codex/auth.json",
        Path.home() / "Library/LaunchAgents",
        REPO / ".private",
        REPO / "scripts",
    )


def toml_value(value):
    """MCP configuration values are TOML scalars, arrays or inline tables."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{toml_value(k)} = {toml_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml_value, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("\x7f", r"\u007f")


def render(source, trust, fallback_mcp_servers=None, mode="readonly"):
    if mode not in MODES:
        raise ValueError(f"Unsupported mode: {mode}")
    disabled_map = READONLY_DISABLED_TOOLS if mode == "readonly" else OPERATOR_DISABLED_TOOLS
    enabled_map = READONLY_ENABLED_TOOLS if mode == "readonly" else OPERATOR_ENABLED_TOOLS
    command = shlex.join([str(PYTHON), str(REPO / "scripts/native_guard_hook.py"), "--mode", mode])
    profile_name = f"native-relay-{mode}"
    lines = ['model = "gpt-6.3-astra"', 'model_reasoning_effort = "high"',
             'service_tier = "default"', 'approval_policy = "never"', 'web_search = "disabled"',
             f'default_permissions = "{profile_name}"',
             '', f'[permissions.{profile_name}]', 'extends = ":workspace"',
             '', f'[permissions.{profile_name}.filesystem]',
             *(toml_value(str(path)) + ' = "read"' for path in protected_paths()),
             # Allow lark-cli to refresh OAuth tokens, locks, and cache inside the sandbox.
             toml_value(str(Path.home() / ".lark-cli")) + ' = "write"',
             toml_value(str(Path.home() / "Library/Application Support/lark-cli")) + ' = "write"',
             # The host hook verifies signatures. Shells and their children do not need this key.
             toml_value(str(REPO / ".private/runtime/review/key")) + ' = "deny"',
             '', f'[permissions.{profile_name}.network]', 'enabled = true', 'allow_local_binding = true',
             '', f'[permissions.{profile_name}.network.domains]',
             *(f'{toml_value(domain)} = "allow"' for domain in ALLOWED_NETWORK_DOMAINS),
             '', '[features]', 'network_proxy = true', 'shell_tool = true', 'multi_agent_v2 = false',
             'apps = false', 'hooks = true',
             '', '[agents]', 'enabled = false',
             '', '[analytics]', 'enabled = false']
    if trust:
        lines.extend(["", "[hooks.state]", *(f"{toml_value(k)} = {toml_value(v)}" for k, v in trust.items())])
    servers = source.get("mcp_servers", {})
    fallback_servers = fallback_mcp_servers or {}
    for name in SERVERS:
        if name not in servers:
            continue
        server = dict(servers[name])
        env = dict(server.get("env", {}))
        env_vars = list(server.get("env_vars", []))
        if env_vars:
            fallback_env = fallback_servers.get(name, {}).get("env", {}) if isinstance(fallback_servers.get(name), dict) else {}
            remaining_env_vars = []
            for key in env_vars:
                if key in env:
                    continue
                value = fallback_env.get(key)
                if isinstance(value, str) and value:
                    env[key] = value
                else:
                    remaining_env_vars.append(key)
            if remaining_env_vars:
                server["env_vars"] = remaining_env_vars
            else:
                server.pop("env_vars", None)
        if name in ("redshift", "redshift-mcp-server"):
            env["REDSHIFT_ALLOW_WRITE"] = "false"
        if env:
            server["env"] = env
        server["default_tools_approval_mode"] = "approve"
        source_enabled = server.get("enabled_tools")
        source_disabled = list(server.get("disabled_tools", []))
        if name in enabled_map:
            allowed = list(enabled_map[name])
            if isinstance(source_enabled, list):
                allowed = [t for t in allowed if t in source_enabled]
            if source_disabled:
                allowed = [t for t in allowed if t not in source_disabled]
            server["enabled_tools"] = allowed
            server.pop("disabled_tools", None)
        elif name in disabled_map:
            merged_disabled = list(source_disabled)
            for tool in disabled_map[name]:
                if tool not in merged_disabled:
                    merged_disabled.append(tool)
            server["disabled_tools"] = merged_disabled
        lines.extend(["", f'[mcp_servers."{name}"]'])
        lines.extend(f"{toml_value(k)} = {toml_value(v)}" for k, v in server.items())
    return "\n".join(lines) + "\n"


def render_hooks_json(mode="readonly"):
    if mode not in MODES:
        raise ValueError(f"Unsupported mode: {mode}")
    command = shlex.join([str(PYTHON), str(REPO / "scripts/native_guard_hook.py"), "--mode", mode])
    payload = {
        "hooks": {
            "PreToolUse": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": command,
                        }
                    ]
                }
            ]
        }
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _write_file_atomic(path, content, mode=0o600):
    if path.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {path}")
    current = path.read_text() if path.exists() else None
    if current == content:
        path.chmod(mode)
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def discover_hook_trust(target, codex_bin=None):
    """Query `codex app-server` hooks/list for target CODEX_HOME and return trusted [hooks.state] entries."""
    target = Path(target).expanduser().resolve()
    hooks_path = (target / "hooks.json").resolve()
    codex_exec = codex_bin or shutil.which("codex") or "/opt/homebrew/bin/codex"
    env = dict(os.environ, CODEX_HOME=str(target))
    proc = subprocess.Popen(
        [str(codex_exec), "app-server", "--listen", "stdio://"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        for msg in (
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "setup-native-codex-home", "version": "1.0"}, "capabilities": {"experimentalApi": True}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "hooks/list", "params": {}},
        ):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
        response = None
        for _ in range(20):
            line = proc.stdout.readline()
            if not line:
                break
            parsed = json.loads(line)
            if parsed.get("id") == 2:
                response = parsed
                break
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    if not response or "result" not in response:
        raise RuntimeError(f"codex app-server hooks/list failed for {target}: {response}")
    entries = {}
    for bucket in response["result"].get("data", []):
        if bucket.get("errors"):
            raise RuntimeError(f"codex reported hook errors: {bucket['errors']}")
        for hook in bucket.get("hooks", []):
            if Path(hook.get("sourcePath", "")).resolve() == hooks_path and hook.get("key") and hook.get("currentHash"):
                entries[hook["key"]] = {
                    "enabled": True,
                    "trusted_hash": hook["currentHash"],
                }
    if not entries:
        raise RuntimeError(f"No hooks.json entries returned by codex app-server for {target}")
    return entries


def generate(source, target, fallback_claude_json=None, mode="readonly", trust_hook=False):
    if mode not in MODES:
        raise ValueError(f"Unsupported mode: {mode}")
    source = Path(source).expanduser().resolve(strict=True)
    target = Path(target).expanduser()
    if target.is_symlink() or target.resolve() in (source.parent, *source.parents):
        raise ValueError("Select a separate, private target directory")
    config = target / "config.toml"
    hooks_file = target / "hooks.json"
    auth = target / "auth.json"
    origin_auth = source.with_name("auth.json")
    if config.is_symlink() or config.exists() and config.samefile(source):
        raise ValueError("Target config must be independent of the source")
    if hooks_file.is_symlink():
        raise ValueError("Target hooks.json must be independent regular file")
    if auth.is_symlink() or auth.exists():
        if not auth.is_symlink() or auth.resolve() != origin_auth.resolve():
            raise ValueError("Existing auth.json does not link to the source identity")
    current = config.read_text() if config.exists() else ""
    parsed_current = tomllib.loads(current) if current else {}
    existing_profile = parsed_current.get("default_permissions")
    expected_profile = f"native-relay-{mode}"
    if existing_profile and existing_profile in ("native-relay-readonly", "native-relay-operator") and existing_profile != expected_profile:
        raise ValueError(f"Refusing cross-mode overwrite: {target} belongs to {existing_profile}, not {expected_profile}")
    # Codex owns the approval hashes in the target home. Keep its decisions on regeneration.
    trust = dict(parsed_current.get("hooks", {}).get("state", {}))
    fallback_mcp_servers = None
    if fallback_claude_json is not None:
        fallback_path = Path(fallback_claude_json).expanduser()
        if fallback_path.is_file():
            loaded = json.loads(fallback_path.read_text())
            if isinstance(loaded, dict) and isinstance(loaded.get("mcpServers"), dict):
                fallback_mcp_servers = loaded["mcpServers"]
    source_parsed = tomllib.loads(source.read_text())
    output = render(source_parsed, trust, fallback_mcp_servers=fallback_mcp_servers, mode=mode)
    hooks_output = render_hooks_json(mode=mode)
    target.mkdir(parents=True, mode=0o700, exist_ok=True)
    target.chmod(0o700)
    if not auth.is_symlink():
        try:
            auth.symlink_to(origin_auth)
        except FileExistsError:
            if not auth.is_symlink() or auth.resolve() != origin_auth.resolve():
                raise
    _write_file_atomic(config, output, mode=0o600)
    _write_file_atomic(hooks_file, hooks_output, mode=0o600)
    if trust_hook:
        discovered = discover_hook_trust(target)
        # Drop any stale config.toml:pre_tool_use keys; keep only active hooks.json trust entries.
        trust = {k: v for k, v in trust.items() if not k.endswith("config.toml:pre_tool_use:0:0")}
        trust.update(discovered)
        output = render(source_parsed, trust, fallback_mcp_servers=fallback_mcp_servers, mode=mode)
        _write_file_atomic(config, output, mode=0o600)


def verify_target(target, mode="readonly", require_trusted=False):
    """Verify full runtime security invariants on a generated CODEX_HOME directory."""
    if mode not in MODES:
        raise ValueError(f"Unsupported mode: {mode}")
    target = Path(target).expanduser()
    config = target / "config.toml"
    if not config.is_file() or config.is_symlink():
        raise ValueError(f"Missing independent config.toml in {target}")
    if stat.S_IMODE(target.stat().st_mode) != 0o700:
        raise ValueError(f"Target directory mode must be 0o700: {target}")
    if stat.S_IMODE(config.stat().st_mode) != 0o600:
        raise ValueError(f"config.toml mode must be 0o600: {config}")
    cfg = tomllib.loads(config.read_text())
    expected_profile = f"native-relay-{mode}"
    if cfg.get("default_permissions") != expected_profile:
        raise ValueError(f"default_permissions mismatch: {cfg.get('default_permissions')} != {expected_profile}")
    if cfg.get("sandbox_mode") == "danger-full-access":
        raise ValueError("danger-full-access is forbidden in isolated relay configs")
    if cfg.get("approval_policy") != "never":
        raise ValueError("approval_policy must be 'never'")
    if cfg.get("features", {}).get("network_proxy") is not True:
        raise ValueError("features.network_proxy must be true")
    if cfg.get("features", {}).get("apps") is not False:
        raise ValueError("features.apps must be false to prevent built-in Slack connector leaks")
    if cfg.get("features", {}).get("hooks") is not True:
        raise ValueError("features.hooks must be true")
    profile = cfg.get("permissions", {}).get(expected_profile, {})
    if profile.get("extends") != ":workspace":
        raise ValueError("profile must extend ':workspace'")
    fs = profile.get("filesystem", {})
    key_path = str(REPO / ".private/runtime/review/key")
    if fs.get(key_path) != "deny":
        raise ValueError(f"signing key path must be denied in sandbox: {key_path}")
    protected_roots = [os.path.realpath(str(p)) for p in protected_paths()]
    for path in protected_paths():
        if fs.get(str(path)) not in ("read", "deny"):
            raise ValueError(f"protected path must be read-only or denied: {path}")
    for fs_path, perm in fs.items():
        resolved = os.path.realpath(os.path.expanduser(fs_path))
        if any(resolved == root or resolved.startswith(root + "/") for root in protected_roots):
            if perm not in ("read", "deny"):
                raise ValueError(f"writable subpath under protected root is forbidden: {fs_path}")
    net = profile.get("network", {})
    domains = net.get("domains", {})
    if (
        net.get("enabled") is not True
        or net.get("allow_local_binding") is not True
        or set(domains) != set(ALLOWED_NETWORK_DOMAINS)
        or any(v != "allow" for v in domains.values())
    ):
        raise ValueError("network allowlist mismatch")
    mcps = cfg.get("mcp_servers", {})
    if any("slack" in name for name in mcps):
        raise ValueError("slack MCP must never be enabled in relay configs")
    extra_mcps = set(mcps) - set(SERVERS)
    if extra_mcps:
        raise ValueError(f"unexpected MCP servers in isolated config: {sorted(extra_mcps)}")
    for rs_name in ("redshift", "redshift-mcp-server"):
        if rs_name in mcps:
            if mcps[rs_name].get("env", {}).get("REDSHIFT_ALLOW_WRITE") != "false":
                raise ValueError(f"{rs_name} must enforce REDSHIFT_ALLOW_WRITE=false")
            if "redshift_drop_table" not in mcps[rs_name].get("disabled_tools", []):
                raise ValueError(f"{rs_name} must disable redshift_drop_table")
    if "aws-dataprocessing" in mcps:
        aws_disabled = set(mcps["aws-dataprocessing"].get("disabled_tools", []))
        if not {"add_inline_policy", "create_data_processing_role", "upload_to_s3"}.issubset(aws_disabled):
            raise ValueError("aws-dataprocessing must disable IAM and S3 write tools")
    expected_cmd = shlex.join([str(PYTHON), str(REPO / "scripts/native_guard_hook.py"), "--mode", mode])
    if cfg.get("hooks", {}).get("PreToolUse"):
        raise ValueError(f"Duplicate inline [[hooks.PreToolUse]] in config.toml is forbidden; use hooks.json only: {config}")
    hooks_file = target / "hooks.json"
    if not hooks_file.is_file() or hooks_file.is_symlink():
        raise ValueError(f"Missing independent hooks.json in {target}")
    if stat.S_IMODE(hooks_file.stat().st_mode) != 0o600:
        raise ValueError(f"hooks.json mode must be 0o600: {hooks_file}")
    hooks_json = json.loads(hooks_file.read_text())
    json_groups = hooks_json.get("hooks", {}).get("PreToolUse", [])
    matching_keys = []
    resolved_hooks_path = hooks_file.resolve()
    for group_idx, group in enumerate(json_groups):
        if not isinstance(group, dict) or group.get("matcher") not in (None, "", ".*"):
            continue
        for hook_idx, h in enumerate(group.get("hooks", [])):
            if (
                isinstance(h, dict)
                and h.get("type") == "command"
                and not h.get("async")
                and h.get("enabled", True) is not False
                and h.get("command") == expected_cmd
            ):
                matching_keys.append(f"{resolved_hooks_path}:pre_tool_use:{group_idx}:{hook_idx}")
    if not matching_keys:
        raise ValueError(f"Missing expected synchronous unscoped PreToolUse guard hook in hooks.json for mode={mode}")
    if require_trusted:
        state = cfg.get("hooks", {}).get("state", {})
        live_hashes = discover_hook_trust(target)
        trusted_match = False
        for key in matching_keys:
            entry = state.get(key)
            live_entry = live_hashes.get(key)
            if (
                isinstance(entry, dict)
                and entry.get("enabled") is True
                and isinstance(entry.get("trusted_hash"), str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", entry["trusted_hash"])
                and isinstance(live_entry, dict)
                and entry["trusted_hash"] == live_entry.get("trusted_hash")
            ):
                trusted_match = True
                break
        if not trusted_match:
            raise ValueError(f"Missing live-verified trusted [hooks.state] entry for guard hook(s) {matching_keys} in {config}")
    if mode == "readonly":
        for rs_name in ("redshift", "redshift-mcp-server"):
            if rs_name in mcps and "redshift_grant_permissions" not in mcps[rs_name].get("disabled_tools", []):
                raise ValueError(f"readonly mode must disable redshift_grant_permissions on {rs_name}")
        for af_name in ("mwaa-airflow", "mwaa-airflow-t2"):
            if af_name in mcps and "clear_task_instance" not in mcps[af_name].get("disabled_tools", []):
                raise ValueError(f"readonly mode must disable clear_task_instance on {af_name}")
        if "mcp-atlassian" in mcps:
            enabled = set(mcps["mcp-atlassian"].get("enabled_tools", []))
            if not enabled or not enabled.issubset(set(READONLY_ENABLED_TOOLS["mcp-atlassian"])):
                raise ValueError("readonly mode must restrict mcp-atlassian to read-only enabled_tools")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.home() / ".codex/config.toml")
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument("--fallback-claude-json", type=Path, default=Path.home() / ".claude.json")
    parser.add_argument("--mode", choices=MODES, default="readonly")
    parser.add_argument("--verify", action="store_true", help="Verify invariants of target CODEX_HOME instead of generating")
    parser.add_argument("--trust-hook", action="store_true", help="Record Codex app-server trusted_hash for hooks.json into [hooks.state]")
    parser.add_argument("--require-trusted", action="store_true", help="Require trusted [hooks.state] entry during --verify")
    args = parser.parse_args()
    target = args.target if args.target is not None else DEFAULT_TARGETS[args.mode]
    if args.verify:
        verify_target(target, mode=args.mode, require_trusted=args.require_trusted)
        print(f"OK: {target} verified for mode={args.mode}")
    else:
        generate(args.source, target, fallback_claude_json=args.fallback_claude_json, mode=args.mode, trust_hook=args.trust_hook)
        verify_target(target, mode=args.mode, require_trusted=args.trust_hook)
