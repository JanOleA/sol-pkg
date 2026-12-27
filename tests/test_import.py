"""blfs_import.py on real pages of the books in books/ (skipped when a book isn't
there). Each test pins down something the importer once got wrong, or a page
shape it has to handle."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import blfs_import as b  # noqa: E402

_roots: dict[str, Path | None] = {}


def book(name: str) -> Path:
    """The book's HTML root, or skip the test if it isn't available here."""
    if name not in _roots:
        if b.book_source(name) is None:
            _roots[name] = None
        elif name == "slfs" and not (shutil.which("xsltproc") and shutil.which("make")):
            _roots[name] = None  # rendering the XML needs them (unless already cached)
            cached = sorted((ROOT / "dev" / ".book-cache").glob("slfs*"))
            if cached and (cached[0] / "index.html").exists():
                _roots[name] = cached[0]
        else:
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    _roots[name] = b.book_root(name)
            except SystemExit:
                _roots[name] = None
    if _roots[name] is None:
        raise unittest.SkipTest(f"the {name} book isn't available")
    return _roots[name]


def import_page(page: str, book_name: str = "blfs") -> dict[str, tuple[dict, dict[str, str]]]:
    """Convert a page as `sol-pkg import PAGE` does: name -> (draft, config files)."""
    root = book(book_name)
    path, only = b.find_page(root, page)
    doc = b.parse_html(path.read_text(encoding="utf-8"))
    sections = b.package_sections(doc)
    if only is not None:
        sections = [s for s in sections if s[0] == only]
    out = {}
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for conv in b.converters(path, root, doc, sections):
            _, draft = conv.convert()
            out[conv.name] = (draft, dict(conv.files))
    return out


def parse_tags(step: str) -> list[str] | None:
    parsed = b.parse_step(step)
    return parsed[1] if parsed else None


def steps_of(draft: dict) -> str:
    return "\n".join(draft["installation"])


class Helpers(unittest.TestCase):
    def test_split_commands(self):
        self.assertEqual(b.split_commands("./configure --prefix=/usr &&\nmake"),
                         ["./configure --prefix=/usr", "make"])
        self.assertEqual(b.split_commands("./configure \\\n  --prefix=/usr"),
                         ["./configure --prefix=/usr"])
        self.assertIsNone(b.split_commands("for i in a b; do\n  echo $i\ndone"))

    def test_parallel_make(self):
        self.assertEqual(b.parallel_make("make"), "make -j{build_jobs}")
        self.assertEqual(b.parallel_make("make install"), "make install")
        self.assertEqual(b.parallel_make("LC_ALL=en_US.UTF-8 make"), "LC_ALL=en_US.UTF-8 make -j{build_jobs}")
        self.assertEqual(b.parallel_make("LC_ALL=C make check"), "LC_ALL=C make check")

    def test_switch_option_name(self):
        self.assertEqual(b.switch_option_name("-D gtk_doc=true"), ("gtk-doc", False))
        self.assertEqual(b.switch_option_name("-D wallpaper=disabled"), ("wallpaper", True))
        self.assertEqual(b.switch_option_name("--disable-static"), ("static", True))
        self.assertEqual(b.switch_option_name("--with-gl"), ("gl", False))

    def test_sizes_and_sbu(self):
        self.assertEqual(b.size_mb("12 MB"), 12.0)
        self.assertEqual(b.parse_sbu("0.4 SBU (add 1.2 SBU for tests)"), (0.4, 1.2))
        self.assertEqual(b.parse_sbu_jobs("13 SBU (Add 19 SBU for tests; both using parallelism=8)"), 8)
        self.assertIsNone(b.parse_sbu_jobs("1.6 SBU (using parallelism=4)"))
        self.assertIsNone(b.parse_sbu_jobs("1.8 SBU"))


class BLFS(unittest.TestCase):
    def test_plain_page(self):
        draft, _ = import_page("wget")["wget"]
        self.assertRegex(draft["meta"]["version"], r"^\d+(\.\d+)+$")
        self.assertTrue(draft["download"][0]["sums"].get("md5sum"))
        self.assertIn("make -j{build_jobs}", steps_of(draft))
        self.assertIn("_review", draft)  # drafts must be reviewed before use

    def test_named_package_information_heading(self):
        # lightdm's is "Lightdm Package Information" (the greeter follows under
        # "Additional download"), sane's "Back Ends Package Information": once
        # "error: no download URL in Package Information"
        draft, _ = import_page("lightdm")["lightdm"]
        urls = [i["urls"][0] for i in draft["download"]]
        self.assertTrue(urls[0].endswith("/lightdm-{version}.tar.gz"), urls)
        self.assertEqual(draft["download"][0]["sums"], {"md5sum": "1e228e940a9e97a59a4e67b07836ad17"})
        self.assertEqual(len(urls), 2)  # the source once, then the greeter
        self.assertIn("lightdm-gtk-greeter", urls[1])
        self.assertIsNotNone(draft.get("sbu"))
        draft, _ = import_page("sane")["sane"]
        self.assertIn("sane-backends", draft["download"][0]["urls"][0])

    def test_test_commands_are_tagged(self):
        """A test suite's command is [test] wherever it is: in a Perl module's
        standard "perl Makefile.PL && make && make test" (once untagged, so
        --skip-tests still ran it), and after wordings like lsof's "The tests should
        be run as the root user" and xwayland's "Then the tests can be run with"."""
        draft, _ = import_page("perl-parse-yapp")["perl-parse-yapp"]
        self.assertIn("user[test]: make test", draft["installation"])
        self.assertIn("user: make -j{build_jobs}", draft["installation"])
        draft, _ = import_page("lsof")["lsof"]
        self.assertIn("root[test]: make check", draft["installation"])
        draft, _ = import_page("xwayland")["xwayland"]
        self.assertIn("test", parse_tags(next(s for s in draft["installation"] if s.endswith("ninja test"))))
        # fltk's "make -C test ... install-linux" installs from the test directory
        draft, _ = import_page("fltk")["fltk"]
        self.assertNotIn("test", parse_tags(next(s for s in draft["installation"] if "make -C test" in s)))

    def test_section_page_by_anchor(self):
        got = import_page("x7driver#libinput")
        self.assertEqual(list(got), ["libinput"])

    def test_section_found_by_name(self):
        self.assertIn("libinput", import_page("libinput"))

    def test_heredoc_becomes_config_file(self):
        draft, files = import_page("linux-pam")["linux-pam"]
        self.assertIn("etc/pam.d/system-auth", files)
        self.assertIn("{config-file:etc/pam.d/system-auth}", steps_of(draft))

    def test_misspelt_dependency_class(self):
        # tesseract's page has class="requrired"; the heading decides the kind
        draft, _ = import_page("tesseract")["tesseract"]
        self.assertIn("leptonica", draft["meta"]["dependencies"]["required"])

    def test_options_from_the_book(self):
        # opencv: a <code class="option"> switch in Command Explanations becomes an option
        draft, _ = import_page("opencv")["opencv"]
        opt = draft["options"]["opencv-extra-modules-path"]
        self.assertTrue(opt["on"].startswith("-D OPENCV_EXTRA_MODULES_PATH="))
        # a switch that turns something off is the "off" text, on when its need is installed
        draft, _ = import_page("xdg-desktop-portal-gtk")["xdg-desktop-portal-gtk"]
        self.assertEqual(draft["options"]["wallpaper"],
                         {"description": draft["options"]["wallpaper"]["description"],
                          "off": "-D wallpaper=disabled", "needs": ["gnome-desktop"]})

    def test_no_book_option_written_into_the_commands(self):
        """A switch the book offers as a choice (<code class="option"> under Command
        Explanations) belongs in an option ({opt:NAME}), not straight in a command:
        appstream once had -D qt=true there, so its choice couldn't be seen or
        switched. Steps already tied to tests or docs are fine."""
        import json
        root = book("blfs")
        not_choices = {"--no-deps", "-C", "-fPIC"}  # pip/tar/CFLAGS markup, not build choices
        found = []
        for f in sorted((ROOT / "db" / "install_db").rglob("*.json")):
            if f.name == "index.json":
                continue
            steps = [s for s in json.loads(f.read_text()).get("installation", [])
                     if not any(t == "test" or t.startswith("opt:") for t in (parse_tags(s) or []))]
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    path, _ = b.find_page(root, f.stem)
            except BaseException:
                continue
            doc = b.parse_html(path.read_text(encoding="utf-8"))
            for section in doc.find_all("div", "commands"):
                for p in section.find_all("p"):
                    code = p.find("code", "option")
                    switch = code.text().strip() if code else ""
                    if switch and switch not in not_choices and any(switch in s for s in steps):
                        found.append(f"{f.stem}: {switch}")
        self.assertEqual(sorted(set(found)), [])

    def test_optional_steps_get_named_options(self):
        draft, _ = import_page("nasm")["nasm"]
        text = steps_of(draft)
        self.assertNotIn("[optional", text)
        self.assertIn("[opt:docs]", text)
        self.assertEqual(draft["download"][1]["option"], "docs")

    def test_web_address_is_not_a_dependency(self):
        # boost's optional list ends with a link to the BLFS wiki: once recorded as
        # 'https-wiki-linuxfromscratch-org-blfs-wiki-boost'
        draft, _ = import_page("boost")["boost"]
        deps = [d for k in ("required", "recommended", "optional") for d in draft["meta"]["dependencies"][k]]
        self.assertFalse([d for d in deps if d.startswith(("http", "ftp"))], deps)

    def test_where_to_find_one_is_not_a_dependency(self):
        # libcanberra: "sound-theme-freedesktop-0.8, or another theme, for example from
        # the gnome-look website" (an outside link): once recorded as 'the-gnome-look-website'
        draft, _ = import_page("libcanberra")["libcanberra"]
        deps = draft["meta"]["dependencies"]
        self.assertIn("sound-theme-freedesktop", deps["recommended"])
        self.assertFalse([d for k in ("required", "recommended", "optional") for d in deps[k]
                          if "gnome-look" in d], deps)

    def test_runtime_in_the_sentence_before_the_links(self):
        # xdg-desktop-portal: "dbus-1.16.2 (at runtime). Furthermore, a backend is needed
        # at runtime for this package to be of any use, such as A, B, C, and/or D"
        deps = import_page("xdg-desktop-portal")["xdg-desktop-portal"][0]["meta"]["dependencies"]
        backends = ["xdg-desktop-portal-gtk", "xdg-desktop-portal-wlr",
                    "xdg-desktop-portal-gnome", "xdg-desktop-portal-lxqt"]
        self.assertLessEqual(set(backends) | {"dbus"}, set(deps["runtime"]))
        self.assertNotIn("fuse", deps["runtime"])
        self.assertIn(backends, deps["one_of"])

    def test_pip_flags_are_not_options(self):
        # the Python module pages explain --upgrade and --force-reinstall for pip, once for all
        self.assertNotIn("options", import_page("Mako")["Mako"][0])

    def test_alternative_in_a_remark(self):
        # "yasm-1.3.0 (or NASM-3.02)"; "libgcrypt (or GnuTLS, for cryptography)"
        deps = import_page("libaom")["libaom"][0]["meta"]["dependencies"]
        self.assertEqual(deps["one_of"], [["yasm", "nasm"]])
        self.assertEqual(deps["recommended"], ["yasm", "nasm"])
        meta = import_page("libsecret")["libsecret"][0]["meta"]
        self.assertIn(["libgcrypt", "gnutls"], meta["dependencies"]["one_of"])
        self.assertEqual(meta["dependency_notes"]["libgcrypt"], "for cryptography")

    def test_alternatives(self):
        def groups(page):
            return import_page(page)[page][0]["meta"]["dependencies"].get("one_of")
        self.assertEqual(groups("adwaita-icon-theme"), [["gtk3", "gtk4"]])             # "GTK-3 or GTK-4"
        self.assertEqual(groups("xdg-utils"), [["lynx", "links", "w3m"]])              # "xmlto with one of ..."
        self.assertEqual(groups("xine-lib"), [["alsa-lib", "pulseaudio", "jack"]])     # "at least one of: ..."
        self.assertEqual(groups("qtwebengine"), [["alsa-lib", "pulseaudio"]])          # "(or both), FFmpeg"
        self.assertIsNone(groups("libxkbcommon"))  # "Xvfb (from Xorg-Server or Xwayland)": inside a remark

    def test_dependency_remarks_kept(self):
        # the remark that would have stopped glycin being left out of gdk-pixbuf
        draft, _ = import_page("gdk-pixbuf")["gdk-pixbuf"]
        notes = draft["meta"]["dependency_notes"]
        self.assertTrue(notes["glycin"].startswith("circular: build gdk-pixbuf without glycin first"))
        self.assertEqual(notes["libavif"], "runtime, deprecated")
        self.assertNotIn("shared-mime-info", notes)  # no remark in the book

    def test_built_with_remark_is_reviewed(self):
        # "libcanberra-0.30 (Built with GTK-3 support)": a candidate for meta.dependency_options
        draft, _ = import_page("notification-daemon")["notification-daemon"]
        self.assertTrue(any(r.startswith("libcanberra: the book says 'Built with GTK-3")
                            and "meta.dependency_options" in r for r in draft["_review"]), draft["_review"])
        draft, _ = import_page("gdk-pixbuf")["gdk-pixbuf"]
        self.assertFalse([r for r in draft["_review"] if "dependency_options" in r])

    def test_tests_needing_a_session(self):
        tags = b.test_session_tags
        self.assertEqual(tags("An already active graphical session with a bus address is necessary to run "
                              "the tests. To test the results, issue ninja test.")[0], ["graphical", "session-bus"])
        self.assertEqual(tags("A session bus address is necessary to run the tests.")[0], ["session-bus"])
        self.assertEqual(tags("The tests must be run in an X session.")[0], ["graphical"])
        for not_all in ("One test needs to be run in an X session.",
                        "One test will fail if you are not in a graphical environment.",
                        "To test the results, ensure Systemd has been rebuilt (if you are interacting via a "
                        "SSH or graphical session, also ensure the server has been built with PAM).",
                        "You can test the notification daemon with notify-send, in a graphical environment."):
            self.assertEqual(tags(not_all)[0], [], not_all)

    def test_link_inside_a_phrase_span(self):
        # "libtirpc-1.3.7, <span class="phrase">Systemd-261.2 (runtime),</span>": the
        # span hid the Systemd link, and its "(runtime)" was taken for libtirpc's remark
        deps = import_page("xorg-server")["xorg-server"][0]["meta"]["dependencies"]
        self.assertIn("libtirpc", deps["recommended"])
        self.assertIn("systemd", deps["recommended"])
        self.assertNotIn("libtirpc", deps.get("runtime", []))
        self.assertIn("systemd", deps["runtime"])
        deps = import_page("wireplumber")["wireplumber"][0]["meta"]["dependencies"]
        self.assertNotIn("pipewire", deps.get("runtime", []))

    def test_python_venv_rewritten(self):
        # each step is a new shell, so activate/deactivate can't work
        draft, _ = import_page("fuse")["fuse"]
        text = steps_of(draft)
        self.assertNotIn("bin/activate", text)
        self.assertNotIn("deactivate", text)


@unittest.skipUnless(shutil.which("make") and shutil.which("xsltproc") and shutil.which("xmllint"),
                     "rendering needs make, xsltproc and xmllint")
class RenderBook(unittest.TestCase):
    """A book's XML sources (a git checkout) rendered with its own Makefile. The fake
    Makefiles write what they were given into index.html."""
    RECORD = '\tmkdir -p $(BASEDIR) && echo "$@ REV=$(REV) RENDERTMP=$(RENDERTMP)" > $(BASEDIR)/index.html\n'

    def render(self, makefile: str) -> tuple[str, Path]:
        with tempfile.TemporaryDirectory() as d:
            src, cache, home = Path(d) / "books" / "lfs-git", Path(d) / "cache", Path(d) / "home"
            src.mkdir(parents=True), home.mkdir()
            (src / "index.xml").write_text("<book/>")
            (src / "Makefile").write_text(makefile)
            env = {**os.environ, "HOME": str(home)}
            with mock.patch.multiple(b, ROOT=Path(d), CACHE_DIR=cache), mock.patch.dict(os.environ, env), \
                    contextlib.redirect_stderr(io.StringIO()):
                out = b.render_book(src)
            return (out / "index.html").read_text(), home

    def test_checkout_with_a_tarball_in_it(self):
        # LFS's Makefile leaves lfs-bootscripts-*.tar.xz in the checkout: the XML is
        # the book, not that tarball
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "books" / "lfs-git"
            src.mkdir(parents=True)
            (src / "index.xml").write_text("<book/>")
            (src / "Makefile").write_text("book:\n")
            (src / "lfs-bootscripts-20250827.tar.xz").write_bytes(b"")
            with mock.patch.multiple(b, BOOKS_DIR=Path(d) / "books", render_book=mock.Mock(return_value=Path(d))), \
                    mock.patch.object(b, "unpack_book") as unpack:
                self.assertEqual(b.book_root("lfs"), Path(d))
                unpack.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_stab_from_the_checkout(self):
        # SLFS: the release book at a release tag (or without git), else the development one,
        # whose links and patch URLs are the development books'
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "slfs-git"
            src.mkdir()
            self.assertEqual(b.book_stab(src), "release")  # no git: a copy of a release
            git = ["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t"]
            (src / "index.xml").write_text("<book/>")
            subprocess.run([*git, "init", "-q"], check=True)
            subprocess.run([*git, "add", "."], check=True)
            subprocess.run([*git, "commit", "-qm", "a"], check=True)
            subprocess.run([*git, "tag", "13.1"], check=True)
            self.assertEqual(b.book_stab(src), "release")
            (src / "index.xml").write_text("<book>new</book>")
            subprocess.run([*git, "commit", "-qam", "b"], check=True)
            self.assertEqual(b.book_stab(src), "development")

    def test_lfs_target_is_book(self):
        # LFS's Makefile has no html target; its chunked HTML is `book`, and its
        # RENDERTMP is a plain $(HOME)/tmp
        text, home = self.render("RENDERTMP = $(HOME)/tmp\nbook:\n" + self.RECORD)
        self.assertTrue(text.startswith("book REV=systemd "), text)
        self.assertNotIn(str(home), text)

    def test_html_target_and_nothing_in_home(self):
        # BLFS and SLFS: `html`; RENDERTMP would default to $(HOME)/tmp (BLFS)
        text, home = self.render("RENDERTMP ?= $(HOME)/tmp\nblfs: html\nhtml:\n" + self.RECORD)
        self.assertTrue(text.startswith("html REV=systemd "), text)
        self.assertNotIn(str(home), text)


class SLFS(unittest.TestCase):
    def test_download_from_introduction(self):
        draft, _ = import_page("socat", "slfs")["socat"]
        urls = [u for d in draft["download"] for u in d["urls"]]
        self.assertTrue(any("socat-{version}" in u for u in urls), urls)
        self.assertTrue(any(u.endswith(".patch") for u in urls), urls)

    def test_runtime_alternatives_linked_by_url(self):
        # flatpak: "Recommended Runtime: drivers (NVIDIA (NVIDIA or NVIDIA-r580) or Mesa)".
        # The links are URLs to GLFS, which once skipped the runtime marking, and the
        # bracket opened before the first link once ended the group after NVIDIA-r580
        deps = import_page("flatpak", "slfs")["flatpak"][0]["meta"]["dependencies"]
        self.assertEqual(deps["one_of"], [["nvidia", "nvidia-r580", "mesa"]])
        self.assertLessEqual({"nvidia", "nvidia-r580", "mesa"}, set(deps["runtime"]))

    def test_providers_in_brackets_after_a_name(self):
        # scenefx: "libdrm, GBM (libgbm or Mesa), Glslang, OpenGL + EGL + GLESv2 (libglvnd
        # or Mesa; Mesa's GL is not supported), ...": the links in the brackets were
        # taken as a remark about libdrm's and Glslang's, and Mesa was left out
        deps = import_page("scenefx", "slfs")["scenefx"][0]["meta"]["dependencies"]
        self.assertLessEqual({"libgbm", "libglvnd", "mesa", "libdrm", "glslang"}, set(deps["required"]))
        self.assertEqual(deps["required"].count("mesa"), 1)
        self.assertEqual(deps["one_of"], [["libgbm", "mesa"], ["libglvnd", "mesa"]])

    def test_note_box_before_download(self):
        # Go's page has a Note (an <h3>) before the Download line, which once
        # ended the introduction early: "no download URL in Package Information"
        draft, _ = import_page("go", "slfs")["go"]
        self.assertIn("go{version}", draft["download"][0]["urls"][0])


if __name__ == "__main__":
    unittest.main()
