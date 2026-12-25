"""elf.py: the sonames ELF files provide and need, from small ELF files made here."""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import elf  # noqa: E402

BASE = 0x10000  # where the one loaded segment, the whole file, goes


def make_elf(path: Path, soname: str | None = None, needed=(), bits: int = 64, little: bool = True,
             e_type: int = elf.ET_DYN, dynamic: bool = True) -> str:
    end = "<" if little else ">"
    head_fmt = end + ("HHIQQQIHHH" if bits == 64 else "HHIIIIIHHH") + "HHH"
    ph_fmt = end + ("IIQQQQQQ" if bits == 64 else "IIIIIIII")
    dyn_fmt = end + ("qQ" if bits == 64 else "iI")
    strtab, offsets = b"\0", {}
    for name in [soname, *needed]:
        if name is not None and name not in offsets:
            offsets[name] = len(strtab)
            strtab += name.encode() + b"\0"
    entries = [(elf.DT_NEEDED, offsets[n]) for n in needed] + ([(elf.DT_SONAME, offsets[soname])] if soname else [])
    phoff = 16 + struct.calcsize(head_fmt)
    nph = 2 if dynamic else 1
    dyn_off = phoff + nph * struct.calcsize(ph_fmt)
    dyn_size = (len(entries) + 3) * struct.calcsize(dyn_fmt)
    str_off = dyn_off + dyn_size
    total = str_off + len(strtab)
    entries = [(elf.DT_STRTAB, BASE + str_off), (10, len(strtab)), *entries, (elf.DT_NULL, 0)]  # 10: DT_STRSZ

    def ph(p_type, offset, vaddr, size):
        if bits == 64:
            return struct.pack(ph_fmt, p_type, 4, offset, vaddr, vaddr, size, size, 8)
        return struct.pack(ph_fmt, p_type, offset, vaddr, vaddr, size, size, 4, 4)

    ident = b"\x7fELF" + bytes([2 if bits == 64 else 1, 1 if little else 2, 1]) + bytes(9)
    data = ident + struct.pack(head_fmt, e_type, 62, 1, 0, phoff, 0, 0, 16 + struct.calcsize(head_fmt),
                               struct.calcsize(ph_fmt), nph, 0, 0, 0)
    data += ph(elf.PT_LOAD, 0, BASE, total)
    if dynamic:
        data += ph(elf.PT_DYNAMIC, dyn_off, BASE + dyn_off, dyn_size)
    data += b"".join(struct.pack(dyn_fmt, t, v) for t, v in entries) + strtab
    path.write_bytes(data)
    return str(path)


class Dynamic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_library_and_program(self):
        for bits in (64, 32):
            for little in (True, False):
                with self.subTest(bits=bits, little=little):
                    lib = make_elf(self.dir / "libfoo.so.1.2", "libfoo.so.1", ["libc.so.6", "libz.so.1"],
                                   bits=bits, little=little)
                    self.assertEqual(elf.dynamic(lib), ("libfoo.so.1", ["libc.so.6", "libz.so.1"]))
                    prog = make_elf(self.dir / "foo", None, ["libfoo.so.1"], bits=bits, little=little,
                                    e_type=elf.ET_EXEC)
                    self.assertEqual(elf.dynamic(prog), (None, ["libfoo.so.1"]))

    def test_not_a_dynamic_elf(self):
        static = make_elf(self.dir / "static", dynamic=False, e_type=elf.ET_EXEC)
        obj = make_elf(self.dir / "foo.o", "x", e_type=1)  # ET_REL: an object file, a kernel module
        text = self.dir / "script"
        text.write_text("#!/bin/sh\n")
        short = self.dir / "short"
        short.write_bytes(Path(make_elf(self.dir / "whole", "libx.so.1")).read_bytes()[:40])
        for p in (static, obj, str(text), str(short), str(self.dir / "missing")):
            with self.subTest(p=os.path.basename(p)):
                self.assertIsNone(elf.dynamic(p))

    def test_sonames(self):
        lib = make_elf(self.dir / "libfoo.so.1.2", "libfoo.so.1", ["libc.so.6"])
        prog = make_elf(self.dir / "foo", None, ["libfoo.so.1", "libbar.so.2"], e_type=elf.ET_EXEC)
        link = self.dir / "libfoo.so.1"
        link.symlink_to("libfoo.so.1.2")
        text = self.dir / "foo.pc"
        text.write_text("Name: foo\n")
        got = elf.sonames([lib, prog, str(link), str(text), str(self.dir / "gone")])
        # the symlink to the library isn't counted twice; libfoo.so.1 is its own
        self.assertEqual(got, {"v": elf.SONAMES_VERSION, "provides": {lib: "libfoo.so.1"},
                               "needs": ["libbar.so.2", "libc.so.6"]})

    def test_library_without_a_soname(self):
        """Tcl's libtcl8.6.so has no soname: what links it needs its file name,
        which is what it provides. A program without one provides nothing."""
        tcl = make_elf(self.dir / "libtcl8.6.so", None, ["libc.so.6"])
        expect = make_elf(self.dir / "expect", None, ["libtcl8.6.so"])
        plugin = make_elf(self.dir / "kio_foo.so", None, ["libc.so.6"])
        got = elf.sonames([tcl, expect, plugin])
        self.assertEqual((got["provides"], got["needs"]), ({tcl: "libtcl8.6.so"}, ["libc.so.6"]))
        # own: only these provide (expect's list has tcl's library, which its build touched)
        got = elf.sonames([tcl, expect], own={expect})
        self.assertEqual((got["provides"], got["needs"]), ({}, ["libc.so.6", "libtcl8.6.so"]))


if __name__ == "__main__":
    unittest.main()
