"""Small helpers for what the tools print and ask."""


def plural(n: int, word: str) -> str:
    """'1 file', '2 files', '2 directories'."""
    return f"{n} {word}" if n == 1 else f"{n} {word[:-1] + 'ies' if word.endswith('y') else word + 's'}"


def format_duration(seconds: float) -> str:
    h, rest = divmod(int(round(seconds)), 3600)
    m, s = divmod(rest, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def ask(question: str) -> bool:
    """The answer to a yes/no question; no is the default, also for Ctrl-C and Ctrl-D."""
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
