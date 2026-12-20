"""The sonames ELF files provide and need, read with the standard library only
(no readelf: it has to work in the LFS chroot, before binutils is final).

A shared library names itself in its dynamic section (DT_SONAME, e.g. libz.so.1),
and every dynamically linked program or library names the libraries it needs
(DT_NEEDED). Recorded for each installed package (files/<pkg>.sonames), they
tell which packages link against which, e.g. before uninstalling one.
"""
import os
import re
import stat
import struct

ET_EXEC, ET_DYN = 2, 3
PT_LOAD, PT_DYNAMIC = 1, 2
DT_NULL, DT_NEEDED, DT_STRTAB, DT_SONAME = 0, 1, 5, 14
MAX_DYNAMIC = 1 << 20  # a real dynamic section is a few hundred bytes
MAX_NAME = 4096
# a shared library without a soname (DT_SONAME), such as Tcl's libtcl8.6.so, expect's
# libexpect5.45.4.so or perl's libperl.so: what links it records its file name, which
# is what the loader looks for, so that is the name it provides
UNNAMED_LIBRARY_RE = re.compile(r"lib[^/]*\.so(\.[0-9][^/]*)?$")
# the version of the .sonames this writes: 2 since a library without a soname provides
# its file name, and only the files a package created provide (installed_db.package_sonames)
SONAMES_VERSION = 2


class _Bad(Exception):
    pass


def _read(f, offset: int, size: int) -> bytes:
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise _Bad("short read")
    return data


def dynamic(path: str) -> tuple[str | None, list[str]] | None:
    """(soname, needed) of an ELF executable or shared library, or None for
    anything else: not ELF, an object file or static archive, a statically
    linked program, or a file that can't be read or makes no sense."""
    try:
        with open(path, "rb") as f:
            ident = f.read(16)
            if len(ident) < 16 or ident[:4] != b"\x7fELF" or ident[4] not in (1, 2) or ident[5] not in (1, 2):
                return None
            is64, end = ident[4] == 2, "<" if ident[5] == 1 else ">"
            head_fmt = end + ("HHIQQQIHHH" if is64 else "HHIIIIIHHH")
            e_type, _, _, _, phoff, _, _, _, phentsize, phnum = struct.unpack(
                head_fmt, _read(f, 16, struct.calcsize(head_fmt)))
            ph_fmt = end + ("IIQQQQQQ" if is64 else "IIIIIIII")
            ph_size = struct.calcsize(ph_fmt)
            if e_type not in (ET_EXEC, ET_DYN) or phentsize < ph_size:
                return None
            loads, dyn = [], None
            for i in range(phnum):
                fields = struct.unpack(ph_fmt, _read(f, phoff + i * phentsize, ph_size))
                if is64:
                    p_type, _, offset, vaddr, _, filesz, _, _ = fields
                else:
                    p_type, offset, vaddr, _, filesz, _, _, _ = fields
                if p_type == PT_LOAD:
                    loads.append((vaddr, filesz, offset))
                elif p_type == PT_DYNAMIC:
                    dyn = (offset, filesz)
            if dyn is None:  # statically linked
                return None
            entry_fmt = end + ("qQ" if is64 else "iI")
            entry_size = struct.calcsize(entry_fmt)
            raw = _read(f, dyn[0], min(dyn[1], MAX_DYNAMIC) // entry_size * entry_size)
            strtab, soname, needed = None, None, []
            for tag, val in struct.iter_unpack(entry_fmt, raw):
                if tag == DT_NULL:
                    break
                if tag == DT_STRTAB:
                    strtab = val
                elif tag == DT_SONAME:
                    soname = val
                elif tag == DT_NEEDED:
                    needed.append(val)
            if strtab is None:
                return None
            # DT_STRTAB is an address: the file offset is where a loaded segment puts it
            base = next((off + strtab - va for va, size, off in loads if va <= strtab < va + size), None)
            if base is None:
                return None

            def name(at: int) -> str:
                f.seek(base + at)
                s = f.read(MAX_NAME).split(b"\0", 1)[0]
                return s.decode("utf-8", "replace")

            return (name(soname) if soname is not None else None), [name(n) for n in needed]
    except (OSError, struct.error, _Bad, OverflowError, ValueError):
        return None


def sonames(paths, own=None) -> dict:
    """{"provides": {path: soname}, "needs": [soname, ...]} of the regular files
    among paths (symlinks to a library are left out: the file they point to is
    what counts). A library without a soname provides its file name. own: the
    files that count as providing (those the package created); None: all of them.
    "needs" leaves out the sonames those provide."""
    provides, needs = {}, set()
    for p in paths:
        try:
            if not stat.S_ISREG(os.lstat(p).st_mode):
                continue
        except OSError:
            continue
        info = dynamic(p)
        if info is None:
            continue
        soname, needed = info
        if soname is None and UNNAMED_LIBRARY_RE.match(os.path.basename(p)):
            soname = os.path.basename(p)
        if soname and (own is None or p in own):
            provides[p] = soname
        needs.update(needed)
    return {"v": SONAMES_VERSION, "provides": dict(sorted(provides.items())),
            "needs": sorted(needs - set(provides.values()))}
