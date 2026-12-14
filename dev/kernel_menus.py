#!/usr/bin/env python3
"""kernel_menus: write the menuconfig locations of the kernel options packages need.

Usage: kernel_menus.py KERNEL_TREE [--check]

Package files list the kernel options they need by symbol ("kernel", see
docs/packages.md); `sol-pkg kernel` shows each one where `make menuconfig` has
it. Where that is comes from each database's kernel.json ("menus"), which this
script writes from a kernel source tree's Kconfig files (x86): for every symbol
the database's packages (and its "system" list) name, and the symbols above
them in the menus, the prompt, the type and the path of menus to it.

  KERNEL_TREE  a kernel source tree, or just its Kconfig files (a distribution's
               kernel headers often have them: /usr/lib/modules/VERSION/build)
  --check      write nothing; exit 1 if a kernel.json would change (a symbol
               added to a package, or one the tree doesn't have)

The parsing follows kernel-config.py in the SLFS book's sources (MIT License,
Copyright 2023 The LFS Editors), which draws the books' menuconfig trees: an
entry depending on the one above it is shown under it, as menuconfig does.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import kernel  # noqa: E402
from packages import load_index, load_json  # noqa: E402
import settings  # noqa: E402

CHOICE_BIT = 1 << 30


class Kconfig:
    """The menu tree of a kernel source tree: entries in menuconfig's order."""

    def __init__(self, tree: Path, srcarch: str = "x86"):
        self.tree = tree
        self.srcarch = srcarch
        self.stack: list[tuple] = []  # (key, menu id)
        self.if_stack: list[list[str]] = []
        self.menu_id = 1
        self.parent: dict = {}   # key or menu id -> the key or menu id it is shown under
        self.entries: list[dict] = []
        self.load("Kconfig")

    def cur_menu(self) -> int:
        return self.stack[-1][1] if self.stack else 0

    def cur_if(self) -> list[str]:
        return list(self.if_stack[-1]) if self.if_stack else []

    def pop_while(self, cond) -> None:
        while self.stack and cond(self.stack[-1][0]):
            self.stack.pop()

    @staticmethod
    def clean_dep(d: str) -> str:
        d = d.strip()
        if d.endswith("=y") or d.endswith("=M"):
            d = d[:-2]
        elif d.endswith(' != ""'):
            d = d[:-6]
        return d

    def entry(self, buf: list[str]) -> None:
        first = buf[0].strip()
        is_choice = first == "choice"
        is_menu = buf[0].startswith("menu") or is_choice
        plain_menu = buf[0].startswith("menu ") or is_choice
        key = None if plain_menu else buf[0].split()[1].strip()
        title = buf[0][len("menu "):] if plain_menu else None
        deps = ["menu"] + self.cur_if()
        shown_if = []  # bool "..." if EXPERT: the prompt is shown only then (the value has a default)
        klass = None
        for line in buf[1:]:
            line = line.strip()
            if line.startswith("depends on "):
                deps += [self.clean_dep(x) for x in line[len("depends on "):].split("&&")]
            elif line.startswith("prompt"):
                title = line[len("prompt "):]
            else:
                for prefix in ("tristate", "bool", "string", "int", "hex"):
                    if line.startswith(prefix + " "):
                        title, klass = line[len(prefix) + 1:], prefix
                    elif line == prefix or line.startswith("def_" + prefix + " "):
                        klass = prefix
                    else:
                        continue
                    if '"' in line:
                        tail = line[line.rfind('"') + 1:].strip()
                        if tail[:3] == "if ":
                            shown_if += [self.clean_dep(x) for x in tail[3:].split("&&")]
        real = list(deps)
        deps += shown_if
        self.pop_while(lambda k: k not in deps)
        self.menu_id += is_menu
        ikey = key or self.menu_id
        fa = None
        if self.stack:
            fa = self.stack[-1][0]
            if fa == "menu":
                fa = self.cur_menu() & ~CHOICE_BIT
            self.parent[ikey] = fa
        if title:
            title = title.strip().lstrip('"')
            title = title[:title.find('"')] if '"' in title else title
        self.entries.append({"key": ikey, "title": title or "", "type": klass or "string",
                             "submenu": is_menu, "choice": bool(self.cur_menu() & CHOICE_BIT),
                             "visible_if": fa if isinstance(fa, str) and fa in shown_if and fa not in real
                             else None})
        menu = self.menu_id if is_menu else self.cur_menu()
        menu |= CHOICE_BIT if is_choice else 0
        self.stack.append((key or "menu", menu) if is_menu else (key, menu))

    def load(self, name: str) -> None:
        buf: list[str] = []
        path = self.tree / name.replace("$(SRCARCH)", self.srcarch)
        if not path.is_file():
            # kernel headers lack some: other architectures' (crypto/Kconfig sources them
            # all), Documentation/Kconfig
            if not name.startswith("arch/"):
                print(f"note: {path} is missing; its options are left out", file=sys.stderr)
            return
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if buf:
                    if line.startswith("\t") or line.startswith("    "):
                        buf.append(line)
                        continue
                    self.entry(buf)
                    buf = []
                if line.startswith("source") or line.startswith("\tsource"):
                    self.load(line.strip().split()[1].strip('"'))
                elif line.startswith(("config", "menu", "choice")):
                    buf = [line]
                elif line.startswith(("endmenu", "endchoice")):
                    self.pop_while(lambda k: k != "menu")
                    self.stack.pop()
                elif line.startswith("if "):
                    self.if_stack.append(self.cur_if() + [x.strip() for x in line[3:].split("&&")])
                elif line.startswith("endif"):
                    self.if_stack.pop()
        if buf:
            self.entry(buf)

    def menus(self, symbols: set[str]) -> dict[str, dict]:
        """kernel.json's "menus" for these symbols and the symbols above them,
        in menuconfig's order. KeyError for a symbol the tree doesn't have."""
        by_key = {}
        for i, e in enumerate(self.entries):
            by_key.setdefault(e["key"], (i, e))  # a symbol defined twice: menuconfig shows the first
        missing = sorted(s for s in symbols if s not in by_key or not by_key[s][1]["title"])
        if missing:
            raise KeyError(", ".join(missing))
        out = {}
        todo = list(symbols)
        while todo:
            sym = todo.pop()
            if sym in out:
                continue
            path = []
            k = self.parent.get(sym)
            while k is not None:
                e = by_key[k][1] if k in by_key else None
                if e and e["title"]:
                    path.insert(0, k if isinstance(k, str) else e["title"])
                    if isinstance(k, str):
                        todo.append(k)
                k = self.parent.get(k)
            e = by_key[sym][1]
            # pos: where menuconfig has it, so the menus of two databases can be shown together
            item = {"prompt": e["title"], "type": "choice" if e["choice"] else e["type"], "path": path,
                    "pos": by_key[sym][0]}
            if e["submenu"] and isinstance(e["key"], str):
                item["submenu"] = True
            if e["visible_if"]:
                item["visible_if"] = e["visible_if"]  # only shown with it: not needed for it
            out[sym] = item
        return dict(sorted(out.items(), key=lambda kv: by_key[kv[0]][0]))


def kernel_version(tree: Path) -> str:
    v = {}
    for line in (tree / "Makefile").read_text().splitlines():
        for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"):
            if line.startswith(k + " ="):
                v[k] = line.split("=", 1)[1].strip()
    return ".".join(v.get(k, "?") for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"))


def used_symbols(db_root: Path, table: dict) -> set[str]:
    """The symbols the database's packages and its kernel.json "system" name."""
    out = set()
    groups = list(table.get("system", []))
    for rel in load_index(db_root).values():
        groups += load_json(db_root / rel).get("kernel", [])
    for g in groups:
        if isinstance(g, dict):
            out |= set(g.get("config", {}))
            out |= {t[len("kernel:"):] for t in kernel.when_tags(g) if t.startswith("kernel:")}
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    check = "--check" in argv
    if len(args) != 1 or set(argv) - set(args) - {"--check"}:
        print(__doc__.rstrip())
        return 2
    tree = Path(args[0])
    if not (tree / "Kconfig").is_file():
        print(f"{tree} has no Kconfig", file=sys.stderr)
        return 2
    kc = Kconfig(tree)
    version = kernel_version(tree)
    db_dir = settings.get().db_dir
    changed = False
    for db_root in sorted(p for p in db_dir.iterdir() if p.is_dir()):
        path = db_root / kernel.TABLE
        table = json.loads(path.read_text()) if path.is_file() else {}
        symbols = used_symbols(db_root, table)
        if not symbols and not path.is_file():
            continue
        try:
            menus = kc.menus(symbols)
        except KeyError as e:
            print(f"{db_root.name}: not in {tree}'s Kconfig: {e.args[0]}", file=sys.stderr)
            return 1
        new = {**({"name": table["name"]} if "name" in table else {}), "kernel": version,
               **{k: v for k, v in table.items() if k not in ("name", "kernel", "menus")}, "menus": menus}
        if new.get("menus") == table.get("menus"):
            continue
        changed = True
        if check:
            print(f"{path} is out of date")
            continue
        path.write_text(kernel.dump_table(new))
        print(f"wrote {path} ({len(menus)} symbols, Linux {version})")
    return 1 if check and changed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
