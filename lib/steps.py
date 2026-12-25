"""The step syntax of a package's "installation" list: what the runner, the
validator and the other tools all read.

    role[tag,tag]: command      role is user or root; tags are optional

Tags: test, critical, may-fail, graphical, session-bus, matches-fail (KNOWN_TAGS), if:PKG / if-not:PKG
(conditional_tag), opt:NAME / opt-not:NAME (options.py). A command may hold
placeholders ({nproc}, {version}, ...) and be a whole {config-file:...}.
"""
import re

# role[tag,tag]: command   (tags optional; DOTALL: a command may span several lines, e.g. a heredoc)
STEP_RE = re.compile(r"^(user|root)(?:\[([^\]]*)\])?:\s*(.*)$", re.IGNORECASE | re.DOTALL)

# optional: only with --optional; test: skipped with --skip-tests; critical: a test suite
# the book says not to skip: it runs even with --skip-tests, and a failure counts as a
# test's, not as an incomplete build (runner.incomplete); may-fail: failure is
# logged but the install continues; if:PKG / if-not:PKG (not listed here): only when
# PKG is / is not installed; graphical: only in a graphical session; session-bus: run
# under dbus-run-session; matches-fail: a check such as grep, where finding something (exit
# 0) is the failure and finding nothing (exit 1) is a pass
KNOWN_TAGS = {"test", "critical", "may-fail", "graphical", "session-bus", "matches-fail"}

# (?<!\$) so shell variables like ${foo} are not mistaken for placeholders
PLACEHOLDER_NAME_RE = re.compile(r"(?<!\$)\{([a-z_][a-z0-9_]*)\}")

# {config-file:SRC[,DEST[,MODE]]}; must be the whole command. SRC is relative to the
# package's files directory (security/linux-pam/ for security/linux-pam.json)
CONFIG_FILE_RE = re.compile(r"\{config-file:([^}]*)\}")


def parse_step(cmd: str) -> tuple[str, list[str], str] | None:
    """'user[optional,test]: make check' -> ('user', ['optional', 'test'], 'make check')."""
    m = STEP_RE.match(cmd)
    if not m:
        return None
    tags = [t.strip() for t in m.group(2).split(",")] if m.group(2) is not None else []
    return m.group(1).lower(), tags, m.group(3)


def conditional_tag(tag: str) -> tuple[bool, str] | None:
    """'if:PKG' -> (True, PKG), 'if-not:PKG' -> (False, PKG), anything else -> None."""
    if tag.startswith("if:"):
        return True, tag[3:]
    if tag.startswith("if-not:"):
        return False, tag[7:]
    return None


def parse_config_file_args(args: str) -> tuple[str, str, int]:
    """'SRC[,DEST[,MODE]]' from {config-file:...} -> (src, dest, mode).

    SRC is a path inside the package's files directory, DEST defaults to /SRC,
    MODE is octal and defaults to 644. Raises ValueError if malformed."""
    parts = [a.strip() for a in args.split(",")]
    if not 1 <= len(parts) <= 3 or not all(parts):
        raise ValueError("expected {config-file:SRC}, {config-file:SRC,DEST} or {config-file:SRC,DEST,MODE}")
    src = parts[0]
    src_parts = src.split("/")
    if src.startswith("/") or ".." in src_parts or "" in src_parts or "." in src_parts:
        raise ValueError(f"config file '{src}' must be a plain relative path inside the package's files directory")
    dest = parts[1] if len(parts) > 1 else "/" + src
    if not dest.startswith("/") or dest.endswith("/"):
        raise ValueError(f"config file destination '{dest}' must be an absolute file path")
    mode = 0o644
    if len(parts) == 3:
        if not re.fullmatch(r"[0-7]{3,4}", parts[2]):
            raise ValueError(f"config file mode '{parts[2]}' must be octal, e.g. 644 or 0600")
        mode = int(parts[2], 8)
    return src, dest, mode
