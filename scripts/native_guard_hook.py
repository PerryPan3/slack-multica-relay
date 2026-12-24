#!/usr/bin/env python3
"""Fail-closed PreToolUse policy for dual-role (readonly / operator) native Slack runtimes."""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import sys
from uuid import UUID

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
OWNER = "U074Z9G01U6"
MODES = ("readonly", "operator")

READONLY_DENIED = "当前角色为只读审查官（Perry Reviewer），禁止执行外部写操作；请仅提供只读审查、分析或本地测试结果。"
COLLEAGUE = "当前请求并非 Perry 本人触发，外部写操作已拦截。"
UNVERIFIED = "无法核验本次 Multica run 对应的 Slack 触发人签名与范围，已拦截外部写操作。"
PROTECTED = "禁止修改受保护的凭据、运行配置或 LaunchAgents 路径。"
HARD_BLOCKED = "该操作属于永久禁止的高危红线（如删表、强制覆盖主干分支、直发 Slack MCP 或 AWS IAM 写入）。"
UNKNOWN = "无法核验该工具或命令的操作范围，默认拒绝。"

SQL_WRITES = re.compile(
    r"\b(?:insert|update|delete|drop|alter|truncate|create|grant|revoke|copy|unload|merge|vacuum|call|into|attach|detach|optimize|outfile)\b",
    re.I,
)
SQL_TOKENS = re.compile(r"""--[^\r\n]*|/\*(?:(?!/\*|\*/)[\s\S])*\*/|'(?:''|[^'])*'|"(?:""|[^"])*" """.strip())
ALWAYS_BLOCKED_MCP_OPS = frozenset({
    "redshift_drop_table",
    "add_inline_policy",
    "create_data_processing_role",
    "upload_to_s3",
})
OPERATOR_ONLY_MCP_OPS = frozenset({
    "redshift_grant_permissions",
    "clear_task_instance",
})
PROTECTED_BRANCHES = frozenset({"main", "master", "production", "prod"})

LOCAL_SAFE_COMMANDS = frozenset("""
    ls pwd cat head tail grep rg sed cut wc sort uniq tr diff echo printf true false test [ stat file
    du dirname basename realpath readlink jq mkdir touch cp mv chmod chown tee ln install
    truncate rmdir dd pytest ruff vitest tsc date find which nl
""".split())


def current_trigger_sender():
    """Cryptographically verify the active Multica run and return its authenticated Slack senderUserId."""
    from slack_intent import verified

    issue, task, workspace = (
        str(UUID(os.environ[k])) for k in ("MULTICA_ISSUE_ID", "MULTICA_TASK_ID", "MULTICA_WORKSPACE_ID")
    )
    server = os.environ.get("MULTICA_SERVER_URL") or os.environ["MULTICA_API_URL"]
    spec = importlib.util.spec_from_file_location("native_relay_source", Path(REPO) / "scripts/slack-reply.py")
    relay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(relay)
    cfg = {"workspaceId": workspace, "serverUrl": server}
    if os.environ.get("MULTICA_PROFILE"):
        cfg["profile"] = os.environ["MULTICA_PROFILE"]
    if os.environ.get("MULTICA_CLI_PATH"):
        cfg["multicaBin"] = os.environ["MULTICA_CLI_PATH"]
    runs = relay.multica_json(cfg, ["issue", "runs", issue])
    run, = [r for r in runs if r["id"] == task and r["issue_id"] == issue and r["workspace_id"] == workspace]
    if run["status"] != "running":
        raise ValueError("inactive run")
    record = relay.multica_json(cfg, ["issue", "get", issue])
    if (
        record["id"] != issue
        or record["workspace_id"] != workspace
        or record["assignee_type"] != "agent"
        or record["assignee_id"] != run["agent_id"]
    ):
        raise ValueError("issue scope")
    source = record["description"] or ""
    root = relay.envelope_from_text(source)["eventPayload"]
    thread = (root["teamId"], root["channelId"], root["threadTs"])

    def digest(parts):
        return hashlib.sha256(":".join(parts).encode()).hexdigest()

    first_line = source.splitlines()[0] if source.splitlines() else ""
    thread_hash = digest(thread)
    root_scope_agent = os.getenv("MULTICA_REVIEWER_AGENT_ID") or os.getenv("RELAY_REVIEWER_AGENT_ID") or run["agent_id"]
    expected_root_marker = f"<!-- relay-thread:{digest((workspace, record['project_id'], root_scope_agent))}:{thread_hash} -->"
    expected_subtask_marker = f"<!-- relay-subtask:{digest((workspace, record['project_id'], run['agent_id']))}:{thread_hash} -->"
    root_envelope = relay.envelope_from_text(source)
    if first_line == expected_subtask_marker:
        expected_parent = root_envelope.get("task", {}).get("parentIssueId")
        if not record.get("parent_issue_id") or not expected_parent or record.get("parent_issue_id") != expected_parent:
            raise ValueError("mismatched parent_issue_id on subtask")
    elif first_line == expected_root_marker:
        if record.get("parent_issue_id"):
            raise ValueError("unexpected parent_issue_id on root issue")
    else:
        raise ValueError("issue marker")

    comment = run.get("trigger_comment_id")
    if comment is not None:
        comment = str(UUID(comment))
        rows = relay.multica_json(cfg, ["issue", "comment", "list", issue, "--thread", comment, "--tail", "0"])
        row, = [r for r in rows if r["id"] == comment and r["issue_id"] == issue and not r.get("source_task_id")]
        source = row["content"] or ""

    envelope = relay.envelope_from_text(source)
    event = envelope["eventPayload"]
    owner = os.getenv("RELAY_OWNER_SLACK_USER_ID", OWNER)
    if (
        tuple(event[k] for k in ("teamId", "channelId", "threadTs")) != thread
        or event.get("sourceAppId")
        or event.get("sourceBotId")
        or event["mention"]["id"] != owner
    ):
        raise ValueError("trigger scope")
    if comment:
        comment_first = source.splitlines()[0] if source.splitlines() else ""
        if comment_first != f"<!-- relay-message:{digest((*thread[:2], event['messageTs']))} -->":
            raise ValueError("comment marker")
    ticket = envelope.get("context", {}).get("githubReviewTicket")
    if not isinstance(ticket, str) or not ticket.startswith("intent1."):
        raise ValueError("missing signed ticket")
    key = (Path(REPO) / ".private/runtime/review/key").read_text().strip().encode()
    if not key:
        raise ValueError("missing signing key")
    claim = verified({"event": event, "ticket": ticket}, key)
    if claim.get("sourceAppId") or claim.get("sourceBotId"):
        raise ValueError("signed source is app or bot")
    if claim.get("role") != "operator":
        raise ValueError("signed role must be operator")
    return event["senderUserId"]


def read_sql(sql, dialect):
    if not isinstance(sql, str) or not sql.strip():
        return False
    stripped = SQL_TOKENS.sub(" ", sql).strip().removesuffix(";").strip()
    if (
        not re.match(r"^(?:select|with|explain|show|describe)\b", stripped, re.I)
        or SQL_WRITES.search(stripped)
        or re.search(r"""[;'"\\]|/\*|\*/|\$\w*\$""", stripped)
    ):
        return False
    try:
        import sqlglot
    except ImportError:
        return True
    import logging

    logger = logging.getLogger("sqlglot")
    was_disabled = logger.disabled
    try:
        logger.disabled = True
        from sqlglot import exp

        statements = sqlglot.parse(sql, read=dialect)
        if len(statements) != 1 or statements[0] is None:
            return False
        return not any(isinstance(node, (exp.DDL, exp.DML, exp.Into)) for node in statements[0].walk())
    except (ValueError, RecursionError, sqlglot.errors.SqlglotError):
        return False
    finally:
        logger.disabled = was_disabled


def task_workdir_root(path, mode=None):
    """Return the active isolated task workdir root if path matches the active role/workspace/task workdir."""
    if not isinstance(path, str) or not path:
        return None
    real = os.path.realpath(path)
    prefix = os.path.realpath(os.path.join(REPO, ".private/runtime"))
    role_pat = re.escape(mode) if mode in MODES else r"(?:readonly|operator)"
    match = re.match(
        r"^(" + re.escape(prefix) + r"/runs-" + role_pat + r"/([^/]+)/([^/]+)/workdir)(?:/|$)",
        real,
    )
    if not match:
        return None
    root, ws_dir, task_dir = match.group(1), match.group(2), match.group(3)
    ws_id = os.environ.get("MULTICA_WORKSPACE_ID", "").strip().lower()
    task_id = os.environ.get("MULTICA_TASK_ID", "").strip().lower()
    if not ws_id or not task_id:
        return None
    if not ws_dir.lower().endswith("-" + ws_id.split("-")[-1]):
        return None
    if not task_dir.lower().endswith("-" + task_id.split("-")[-1]):
        return None
    return root


def protected(path, cwd, ancestors=False, allowed_workdir=None):
    if not isinstance(path, str) or not path:
        return False
    expanded = os.path.expanduser(path.replace("${HOME}", os.path.expanduser("~")).replace("$HOME/", "~/"))
    absolute = os.path.realpath(os.path.join(cwd, expanded))
    if allowed_workdir:
        allowed = os.path.realpath(allowed_workdir)
        if absolute == allowed or absolute.startswith(allowed + "/"):
            return False
    home = os.path.expanduser("~")
    roots = (
        home + "/.ssh",
        home + "/.aws",
        home + "/.codex/auth.json",
        home + "/Library/LaunchAgents",
        REPO + "/.private",
        REPO + "/scripts",
    )
    return any(
        absolute == root
        or absolute.startswith(root + "/")
        or (ancestors and root.startswith(absolute.rstrip("/") + "/"))
        for root in roots
    )


def shell_segments(command):
    word = r"""(?:'(?:[^']*)'|"(?:\\.|[^"\\])*"|\\.|[^\s;&|<>()'"\\])+"""
    pattern = re.compile(r"[ \t\r]+|\d*>&\d+|\n|&&|\|\||>>|[;&|<>()]|" + word)
    args = []
    end = 0
    for match in pattern.finditer(command):
        if match.start() != end:
            raise ValueError("invalid shell quoting")
        end = match.end()
        token = match.group()
        if token in (";", "&&", "||", "|", "&", "\n"):
            if args:
                yield args
            args = []
        elif token in ("(", ")"):
            raise ValueError("dynamic shell group")
        elif token.strip() and not re.fullmatch(r"\d*>&\d+", token):
            args.append(shlex.split(token)[0])
    if end != len(command):
        raise ValueError("invalid shell syntax")
    if args:
        yield args


def python_snippet_safe(words):
    index = words.index("-c")
    if index + 1 >= len(words):
        return False
    try:
        tree = ast.parse(words[index + 1])
    except SyntaxError:
        return False
    allowed = {
        "print", "len", "str", "int", "float", "bool", "abs", "round", "list", "tuple", "dict",
        "set", "sum", "sorted", "range", "enumerate", "zip", "any", "all", "min", "max",
        "isinstance", "Path", "loads", "dumps", "safe_load", "get", "items", "keys", "values",
        "read", "read_text", "read_bytes", "split", "splitlines", "strip", "lstrip", "rstrip",
        "join", "startswith", "endswith", "lower", "upper", "replace", "format", "isdigit",
        "append", "extend", "glob", "rglob", "exists", "resolve", "expanduser", "is_file",
        "is_dir", "cwd", "Counter", "defaultdict", "search", "match", "findall", "sub",
        "sha256", "hexdigest", "urlparse", "quote", "unquote", "reader", "DictReader",
        "fromtimestamp", "now", "strftime",
    }
    allowed_modules = (
        "json", "pathlib", "math", "re", "sys", "collections", "datetime",
        "csv", "hashlib", "urllib.parse", "yaml",
    )
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
            if not all(m in allowed_modules for m in modules):
                return False
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "open":
                mode = next((k.value for k in node.keywords if k.arg == "mode"), None)
                if len(node.args) >= 2:
                    mode = node.args[1]
                if mode is None or isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt"):
                    continue
            if name not in allowed:
                return False
    return True


def is_destructive_git_push(words):
    for w in words:
        if w in ("-f", "--force", "--force-with-lease", "--force-if-includes", "--mirror", "--delete", "-d", "--prune"):
            return True
        if w.startswith(("--force-with-lease=", "--force-if-includes=")):
            return True
        # Combined short flags such as -uf, -vd, -fu
        if w.startswith("-") and not w.startswith("--") and any(ch in w[1:] for ch in ("f", "d")):
            return True
    refs = [w for w in words if not w.startswith("-")]
    for ref in refs[1:]:
        if ref.startswith(("+", ":")):
            return True
    return False


def classify_mcp(name, data, mode):
    parts = name.split("__", 2)
    if len(parts) != 3:
        return UNKNOWN, False
    _, server, operation = parts
    if "slack" in server or operation in ALWAYS_BLOCKED_MCP_OPS:
        return HARD_BLOCKED, False
    if operation == "redshift_batch_query":
        queries = data.get("queries")
        if not isinstance(queries, list) or not queries or not all(read_sql(q, "redshift") for q in queries):
            return "仅允许单条只读 SQL。", False
        return None, False
    if operation in {"redshift_query", "execute_query", "redshift_explain", "query", "query_fallback"}:
        sql = data.get("sql", data.get("query"))
        if operation == "query_fallback" and sql == "":
            return None, False
        dialect = "clickhouse" if "clickhouse" in server else "redshift"
        return (None if read_sql(sql, dialect) else "仅允许单条只读 SQL。"), False
    if server == "aws_dataprocessing" and operation.startswith("manage_aws_"):
        op = str(data.get("operation", ""))
        if re.match(r"^(?:get|list|describe|batch-get)-", op):
            return None, False
        return (READONLY_DENIED if mode == "readonly" else None), mode == "operator"
    is_atlassian_write = bool(
        re.match(
            r"(?:jira_|confluence_)(?:batch_)?(?:create|update|delete|transition|assign|add|edit|move|copy|set|upload|remove|link|reply)_",
            operation,
        )
    )
    if operation in OPERATOR_ONLY_MCP_OPS or is_atlassian_write:
        if mode == "readonly":
            return READONLY_DENIED, False
        return None, True
    if (
        re.match(r"(?:(?:jira|confluence)_(?:batch_)?)?(?:get|list|search|check|describe|review|aggregate|resolve|analyze)[_-]", operation)
        or operation in {
            "jira_search", "confluence_search", "connection_check", "redshift_check_table",
            "run_soql_query", "answer_metric", "smoke_check",
        }
    ):
        return None, False
    return UNKNOWN, False


def sed_script_safe(script):
    """Allowlist tokenizer for sed scripts: permits only read/print/substitute without w/W/e/E."""
    if not isinstance(script, str) or not script.strip():
        return False
    n = len(script)
    i = 0
    while i < n:
        ch = script[i]
        if ch in " \t\r\n;{},!$0123456789+-~":
            i += 1
            continue
        # Regex address /.../
        if ch == "/":
            i += 1
            while i < n:
                if script[i] == "\\":
                    i += 2
                    continue
                if script[i] == "/":
                    i += 1
                    break
                i += 1
            else:
                return False
            # Optional regex address flags (e.g. I, M)
            while i < n and script[i] in "IM":
                i += 1
            continue
        # Alternate-delimiter regex address \c...c
        if ch == "\\" and i + 1 < n and not script[i + 1].isalnum() and not script[i + 1].isspace():
            delim = script[i + 1]
            i += 2
            while i < n:
                if script[i] == "\\":
                    i += 2
                    continue
                if script[i] == delim:
                    i += 1
                    break
                i += 1
            else:
                return False
            while i < n and script[i] in "IM":
                i += 1
            continue
        if ch in "pPqQdDnNl=hHgGxz":
            i += 1
            continue
        if ch in ("s", "y") and i + 1 < n:
            delim = script[i + 1]
            if delim.isspace() or delim == "\\":
                return False
            i += 2
            for _ in range(2):
                while i < n:
                    if script[i] == "\\":
                        i += 2
                        continue
                    if script[i] == delim:
                        i += 1
                        break
                    i += 1
                else:
                    return False
            while i < n and script[i].isalnum():
                if script[i] in "wWeE":
                    return False
                i += 1
            continue
        return False
    return True


def classify_shell(command, cwd, workdir, mode, allowed_workdir=None):
    """Fail-closed shell classifier. Inspects ALL segments before returning."""
    if not isinstance(command, str) or not command.strip() or "`" in command or "$(" in command:
        return UNKNOWN, False
    needs_owner = False
    try:
        segments = list(shell_segments(command))
    except ValueError:
        return UNKNOWN, False

    candidate_cwds = [cwd]
    for args in segments:
        while args and (re.match(r"^[\w]+=", args[0]) or args[0] in ("env", "command", "exec")):
            if args[0] == "env" and len(args) > 1 and args[1].startswith("-"):
                return UNKNOWN, False
            args = args[1:]
        if not args:
            continue
        raw_cmd = args[0]
        if raw_cmd in ("$MULTICA_GH_PATH", "${MULTICA_GH_PATH}", "${MULTICA_GH_PATH:-gh}"):
            name = "gh"
        elif raw_cmd in ("$MULTICA_CLI_PATH", "${MULTICA_CLI_PATH}", "${MULTICA_CLI_PATH:-multica}"):
            name = "multica"
        elif not raw_cmd or raw_cmd.startswith("-") or raw_cmd.startswith("$"):
            return UNKNOWN, False
        else:
            name = os.path.basename(raw_cmd).lower()
            if name in ("multica-gh", "gh-wrapper"):
                name = "gh"
        words = args[1:]
        if name == "multica" and words[:1] == ["gh"]:
            name = "gh"
            words = words[1:]
        elif name == "gh" and words[:1] == ["gh"]:
            words = words[1:]

        if name in {"sh", "bash", "zsh"}:
            if len(words) == 2 and words[0] in ("-c", "-lc"):
                for cand in candidate_cwds:
                    denied, sub_owner = classify_shell(words[1], cand, workdir, mode, allowed_workdir=allowed_workdir)
                    if denied:
                        return denied, False
                    needs_owner = needs_owner or sub_owner
                continue
            return UNKNOWN, False

        if name in ("eval", "xargs"):
            return UNKNOWN, False
        if name == "sudo":
            return HARD_BLOCKED, False

        if name == "cd":
            if len(words) != 1 or re.search(r"[\$`*?]", words[0]):
                return UNKNOWN, False
            expanded_cd = os.path.expanduser(words[0])
            new_cwds = [os.path.realpath(os.path.join(c, expanded_cd)) for c in candidate_cwds]
            cwd = new_cwds[-1]
            for nc in new_cwds:
                if nc not in candidate_cwds:
                    candidate_cwds.append(nc)
            continue

        # Check shell redirections into protected paths under any reachable cwd.
        for i, word in enumerate(args):
            if word in (">", ">>"):
                if i + 1 >= len(args) or re.search(r"[\$`*?]", args[i + 1].replace("$HOME/", "").replace("${HOME}/", "")):
                    return UNKNOWN, False
                if any(protected(args[i + 1], c, allowed_workdir=allowed_workdir) for c in candidate_cwds):
                    return PROTECTED, False

        if name in {"find", "rg", "sort"}:
            if name == "find" and any(w in words for w in ("-exec", "-execdir", "-delete", "-ok", "-okdir")):
                return UNKNOWN, False
            if any(w == "--pre" or w.startswith(("--pre=", "--output=")) for w in words):
                return UNKNOWN, False
            if name == "sort" and any(
                w in ("-o", "--output")
                or w.startswith(("-o", "--output="))
                or (w.startswith("-") and not w.startswith("--") and "o" in w[1:])
                for w in words
            ):
                return UNKNOWN, False

        if name == "sed":
            sed_scripts = []
            sed_in_place = False
            i = 0
            while i < len(words):
                w = words[i]
                if w in ("-e", "--expression"):
                    if i + 1 >= len(words):
                        return UNKNOWN, False
                    sed_scripts.append(words[i + 1])
                    i += 2
                    continue
                if w.startswith("--expression="):
                    sed_scripts.append(w.split("=", 1)[1])
                    i += 1
                    continue
                if w.startswith("-e") and len(w) > 2:
                    sed_scripts.append(w[2:])
                    i += 1
                    continue
                if w in ("-i", "--in-place") or w.startswith(("-i", "--in-place=")):
                    sed_in_place = True
                    if w == "-i" and i + 1 < len(words) and words[i + 1] == "":
                        i += 2
                        continue
                    i += 1
                    continue
                if w in ("--quiet", "--silent", "--regexp-extended"):
                    i += 1
                    continue
                if w.startswith("-") and not w.startswith("--") and len(w) > 1 and all(ch in "nruE" for ch in w[1:]):
                    i += 1
                    continue
                if w.startswith("-"):
                    return UNKNOWN, False
                if not sed_scripts:
                    sed_scripts.append(w)
                i += 1
            if not sed_scripts or not all(sed_script_safe(s) for s in sed_scripts):
                return UNKNOWN, False
        else:
            sed_in_place = False

        if name in {"rm", "mv", "cp", "tee", "chmod", "chown", "mkdir", "touch", "ln", "install", "truncate", "rmdir", "perl", "dd"} or sed_in_place:
            for word in words:
                if word.startswith("-") or word in (">", ">>"):
                    continue
                if any(c in word.replace("$HOME/", "").replace("${HOME}/", "") for c in "$*?{}"):
                    return UNKNOWN, False
                if any(
                    protected(
                        word.removeprefix("of="),
                        c,
                        ancestors=name in {"mv", "rm", "rmdir", "chmod", "chown"},
                        allowed_workdir=allowed_workdir,
                    )
                    for c in candidate_cwds
                ):
                    return PROTECTED, False

        if name == "rm":
            flags = "".join(w for w in words if w.startswith("-"))
            if ("r" in flags.lower() or "--recursive" in flags) and ("f" in flags or "--force" in flags):
                for w in words:
                    if w.startswith("-"):
                        continue
                    for c in candidate_cwds:
                        path = os.path.realpath(os.path.join(c, os.path.expanduser(w)))
                        roots = (os.path.realpath("/tmp"), workdir)
                        if not any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots):
                            if protected(w, c, ancestors=True, allowed_workdir=allowed_workdir):
                                return HARD_BLOCKED, False
                            if mode == "readonly":
                                return READONLY_DENIED, False
                            needs_owner = True

        elif name in ("pnpm", "npx", "npm"):
            nested = words[1:] if words[:1] == ["exec"] else words
            if nested[:1] == ["--"]:
                nested = nested[1:]
            if nested[:1] in (["wrangler"], ["git"], ["gh"], ["dbt"]):
                denied, sub_owner = classify_shell(shlex.join(nested), cwd, workdir, mode, allowed_workdir=allowed_workdir)
                if denied:
                    return denied, False
                needs_owner = needs_owner or sub_owner
            elif not nested or nested[0] not in {"test", "lint", "tsc", "vitest", "typecheck", "build", "build:cf"}:
                return UNKNOWN, False

        elif name == "git":
            git_words = list(words)
            while git_words and git_words[0].startswith("-"):
                if git_words[0].startswith(("-c", "--config-env", "--exec-path")) or git_words[0] in ("--git-dir", "--work-tree"):
                    return UNKNOWN, False
                if git_words[0] == "-C" and len(git_words) > 1:
                    git_words = git_words[2:]
                else:
                    git_words = git_words[1:]
            if git_words[:1] == ["push"]:
                if is_destructive_git_push(git_words[1:]):
                    return HARD_BLOCKED, False
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True
            elif not git_words or git_words[0] not in (
                "status", "diff", "show", "log", "branch", "ls-remote", "rev-parse", "rev-list",
                "ls-files", "ls-tree", "grep", "blame", "remote", "fetch", "pull", "clone",
                "checkout", "switch", "add", "commit", "restore", "stash", "merge", "rebase",
                "worktree", "tag", "describe", "cat-file", "diff-tree", "merge-base", "shortlog",
                "version", "help",
            ):
                return UNKNOWN, False

        elif name == "gh":
            if words[:1] == ["pr"] and words[1:2] in (["merge"], ["close"], ["ready"], ["create"], ["edit"]):
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True
            elif words[:1] == ["api"]:
                for i, word in enumerate(words[1:], 1):
                    method = None
                    if word in ("-X", "--method"):
                        method = words[i + 1] if i + 1 < len(words) else ""
                    elif word.startswith(("-X", "--method=")):
                        method = word.removeprefix("-X").removeprefix("--method=").lstrip("=")
                    if (
                        (method is not None and method.upper() != "GET")
                        or word.startswith(("-f", "-F"))
                        or word.split("=")[0] in ("--field", "--raw-field", "--input")
                    ):
                        if mode == "readonly":
                            return READONLY_DENIED, False
                        needs_owner = True
                        break
            elif not (
                (words[:1] == ["pr"] and words[1:2] in (["view"], ["diff"], ["checks"], ["review"], ["list"], ["status"]))
                or (words[:1] == ["run"] and words[1:2] in (["view"], ["list"]))
                or (words[:1] == ["issue"] and words[1:2] in (["view"], ["list"], ["status"]))
                or (words[:1] == ["repo"] and words[1:2] in (["view"], ["list"]))
                or (words[:1] == ["auth"] and words[1:2] == ["status"])
                or words[:1] == ["search"]
            ):
                return UNKNOWN, False

        elif name == "dbt":
            if any(w in ("run", "build", "run-operation", "seed", "snapshot", "retry", "clone") for w in words):
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True
            elif not any(w in ("parse", "compile", "ls", "list", "show", "deps", "debug", "test", "--version") for w in words):
                return UNKNOWN, False

        elif name == "go":
            if not words or words[0] not in ("test", "vet", "build", "list", "version", "env", "doc", "mod"):
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True

        elif name in ("python", "python3"):
            if "-c" in words:
                if not python_snippet_safe(words):
                    return (UNKNOWN if mode == "readonly" else UNKNOWN), False
            elif words[:2] in (["-m", "unittest"], ["-m", "pytest"], ["-m", "py_compile"]) or words[:1] in (["--version"], ["-V"]):
                pass
            else:
                return UNKNOWN, False

        elif name == "uv":
            if words[:1] == ["run"] and len(words) >= 2:
                nested = words[1:]
                sub_cwd = cwd
                while nested and nested[0].startswith("-"):
                    if nested[0] in ("--directory", "-C") and len(nested) > 1:
                        if re.search(r"[\$`*?]", nested[1]):
                            return UNKNOWN, False
                        sub_cwd = os.path.realpath(os.path.join(sub_cwd, os.path.expanduser(nested[1])))
                        nested = nested[2:]
                    elif nested[0].startswith("--directory="):
                        dir_arg = nested[0].split("=", 1)[1]
                        if not dir_arg or re.search(r"[\$`*?]", dir_arg):
                            return UNKNOWN, False
                        sub_cwd = os.path.realpath(os.path.join(sub_cwd, os.path.expanduser(dir_arg)))
                        nested = nested[1:]
                    elif nested[0] in ("--project", "--python", "--with") and len(nested) > 1:
                        nested = nested[2:]
                    else:
                        nested = nested[1:]
                if not nested:
                    return UNKNOWN, False
                denied, sub_owner = classify_shell(shlex.join(nested), sub_cwd, workdir, mode, allowed_workdir=allowed_workdir)
                if denied:
                    return denied, False
                needs_owner = needs_owner or sub_owner
            elif words[:1] not in (["--version"], ["version"]):
                return UNKNOWN, False

        elif name == "node":
            if words[:1] not in (["--version"], ["-v"]):
                return UNKNOWN, False

        elif name == "wrangler":
            if "deploy" in words and "--dry-run" not in words:
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True
            elif "deploy" not in words and "--version" not in words:
                return UNKNOWN, False

        elif name == "launchctl":
            return PROTECTED, False

        elif name == "lark-cli":
            is_help_or_version = (
                words in (["-h"], ["--help"], ["help"], ["--version"], ["version"])
                or (words[:1] in (["help"], ["version"]) and len(words) <= 2)
                or (len(words) >= 2 and len(words) <= 3 and all(not w.startswith("-") for w in words[:-1]) and words[-1] in ("-h", "--help"))
            )
            if not is_help_or_version:
                positionals = [w for w in words if not w.startswith("-")]
                if positionals[:2] != ["auth", "status"]:
                    if positionals[:1] == ["api"]:
                        api_idx = words.index("api")
                        api_args = words[api_idx + 1 :]
                        flag_method = None
                        has_body = False
                        api_positionals = []
                        skip_next = False
                        value_flags = {
                            "--as", "--profile", "--format", "--params", "--headers",
                            "-H", "--header", "--query", "-q", "--timeout",
                            "--page-token", "--page-size", "--output", "-o",
                        }
                        body_flags = {"-d", "--data", "--body", "--data-file", "--file", "-F", "--form", "--json"}
                        for i, w in enumerate(api_args):
                            if skip_next:
                                skip_next = False
                                continue
                            if w in ("-X", "--method"):
                                flag_method = api_args[i + 1].upper() if i + 1 < len(api_args) else ""
                                skip_next = True
                            elif w.startswith("-X") and len(w) > 2:
                                flag_method = w[2:].upper()
                            elif w.startswith("--method="):
                                flag_method = w.split("=", 1)[1].upper()
                            elif w in body_flags or any(w.startswith(f + "=") for f in body_flags):
                                has_body = True
                                if w in body_flags:
                                    skip_next = True
                            elif w in value_flags:
                                skip_next = True
                            elif w.startswith("-"):
                                continue
                            else:
                                api_positionals.append(w)
                        pos_method = api_positionals[0].upper() if api_positionals else ""
                        is_get = (
                            not has_body
                            and (
                                (flag_method == "GET" and pos_method not in {"POST", "PUT", "PATCH", "DELETE"})
                                or (flag_method is None and pos_method == "GET")
                            )
                        )
                        if not is_get:
                            if mode == "readonly":
                                return READONLY_DENIED, False
                            needs_owner = True
                    else:
                        action = next((w for w in positionals[1:] if w.startswith("+")), positionals[1] if len(positionals) > 1 else "")
                        if not re.fullmatch(r"\+?(?:get|list|search|read|fetch|view|describe|check|meta|info|download|export|agenda|notes|messages-list|messages-search|chats-search|chat-messages-list|get-my-tasks|my-tasks|tree|children|comments|history|diff|status|schema)[-_a-z0-9]*", action):
                            if mode == "readonly":
                                return READONLY_DENIED, False
                            needs_owner = True

        elif name == "multica":
            positionals = []
            skip_next = False
            multica_value_flags = {
                "--profile", "--server-url", "--workspace-id", "--output", "--limit",
                "--parent", "--thread", "--tail", "--content", "--content-file",
                "--idempotency-key", "--steer", "--ref", "--dir", "--branch",
            }
            for w in words:
                if skip_next:
                    skip_next = False
                    continue
                if w in multica_value_flags:
                    skip_next = True
                elif w.startswith("-"):
                    continue
                else:
                    positionals.append(w)
            is_help_or_version = (
                words in (["-h"], ["--help"], ["help"], ["--version"], ["version"])
                or (len(words) >= 2 and len(words) <= 3 and all(not w.startswith("-") for w in words[:-1]) and words[-1] in ("-h", "--help"))
            )
            is_read = (
                is_help_or_version
                or positionals[:2] in (
                    ["issue", "get"], ["issue", "list"], ["issue", "search"], ["issue", "runs"],
                    ["issue", "children"],
                    ["skill", "get"], ["skill", "list"], ["agent", "get"], ["agent", "list"],
                    ["runtime", "list"], ["workspace", "get"], ["workspace", "list"],
                    ["repo", "list"], ["repo", "checkout"], ["doc", "get"], ["doc", "list"],
                    ["doc", "search"], ["auth", "status"],
                )
                or positionals[:3] in (["issue", "comment", "list"], ["agent", "skills", "list"])
            )
            active_issue_id = os.environ.get("MULTICA_ISSUE_ID", "").strip()
            has_steer = any(
                w in ("--steer", "--steer-active") or w.startswith(("--steer=", "--steer-active="))
                for w in words
            )
            is_review_receipt_comment = (
                positionals[:3] == ["issue", "comment", "add"]
                and len(positionals) >= 4
                and not has_steer
                and (not active_issue_id or positionals[3] == active_issue_id)
            )
            has_no_start_true = (
                "--no-start" in words or "--no-start=true" in words
            ) and not any(
                w.startswith("--no-start=") and w.lower() != "--no-start=true" for w in words
            )
            is_own_issue_status = (
                bool(active_issue_id)
                and len(positionals) == 4
                and positionals[:2] == ["issue", "status"]
                and positionals[2] == active_issue_id
                and positionals[3] in ("todo", "in_progress", "in_review", "done", "blocked")
                and has_no_start_true
            )
            if not is_read and not is_review_receipt_comment and not is_own_issue_status:
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True

        elif name in ("curl", "wget"):
            method = next((words[i + 1].upper() for i, w in enumerate(words[:-1]) if w in ("-X", "--request")), "GET")
            mutating = (
                name == "wget"
                or method not in ("GET", "HEAD")
                or any(
                    w.startswith(("-d", "-F", "-T", "--data", "--form", "--upload-file", "--json"))
                    or (w.startswith(("-X", "--request=")) and w not in ("-X", "-XGET", "-XHEAD", "--request=GET", "--request=HEAD"))
                    for w in words
                )
            )
            if mutating:
                if mode == "readonly":
                    return READONLY_DENIED, False
                needs_owner = True
            elif any(w in ("-o", "--output", "-K", "--config") or w.startswith(("--output=", "-o")) for w in words):
                return UNKNOWN, False

        elif name not in LOCAL_SAFE_COMMANDS:
            return UNKNOWN, False

    return None, needs_owner


def decide(event, mode=None):
    mode = mode or os.environ.get("RELAY_GUARD_MODE", "readonly")
    if mode not in MODES:
        return UNKNOWN
    name = str(event.get("tool_name", "")).lower()
    data = event.get("tool_input")
    if not isinstance(data, dict):
        return UNKNOWN
    cwd = event.get("cwd", "")
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return UNKNOWN

    allowed_workdir = task_workdir_root(cwd, mode=mode)
    needs_owner = False
    if name.startswith("mcp__"):
        denied, needs_owner = classify_mcp(name, data, mode)
        if denied:
            return denied
    elif name in ("exec_command", "shell_command", "shell", "bash"):
        command = data.get("command", data.get("cmd"))
        if isinstance(command, list):
            command = shlex.join(command)
        if data.get("tty"):
            return UNKNOWN
        workdir = os.path.realpath(os.path.join(cwd, data.get("workdir", "")))
        denied, needs_owner = classify_shell(command, workdir, os.path.realpath(cwd), mode, allowed_workdir=allowed_workdir)
        if denied:
            return denied
    elif name in ("apply_patch", "edit", "write", "multiedit", "write_file", "edit_file"):
        if name == "apply_patch":
            paths = re.findall(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", str(data.get("command", data.get("patch", ""))), re.M)
        else:
            paths = [data.get("file_path", data.get("path"))]
        if not paths or not all(isinstance(p, str) and p for p in paths):
            return UNKNOWN
        if any(protected(p, cwd, allowed_workdir=allowed_workdir) for p in paths):
            return PROTECTED
    elif name == "write_stdin" and not data.get("chars"):
        return None
    elif name not in ("read", "read_file", "glob", "grep", "view_image", "update_plan"):
        return UNKNOWN

    if needs_owner:
        if mode != "operator":
            return READONLY_DENIED
        try:
            sender = current_trigger_sender()
        except Exception:
            return UNVERIFIED
        owner = os.environ.get("RELAY_OWNER_SLACK_USER_ID", OWNER)
        if sender != owner:
            return COLLEAGUE
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, default=os.environ.get("RELAY_GUARD_MODE", "readonly"))
    args = parser.parse_args(argv)
    try:
        reason = decide(json.load(sys.stdin), mode=args.mode)
    except Exception:
        reason = UNKNOWN
    if reason:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                },
                ensure_ascii=False,
            )
        )
    else:
        print("{}")


if __name__ == "__main__":
    main()
