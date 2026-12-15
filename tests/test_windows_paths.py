"""No network devices or Windows hosts are accessed. Metadata is synthetic."""

import argparse
import os
from pathlib import Path, PureWindowsPath
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agent_extensions import _paths
from agent_extensions import perception

DIR = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700)
FILE = SimpleNamespace(st_mode=stat.S_IFREG | 0o600)
LINK = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
JUNCTION = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
SHARES = ("//host/share", "\\\\host\\share", "/\\host/share", "\\/host/share",
          PureWindowsPath(r"\\?\C:\item"), PureWindowsPath(r"\\.\NUL"))
INVALID = ("", "A:", "C:folder", "/folder", r"\folder", r"..\child", r"ok\..\other",
           "folder. /x", "folder./x", "test/file ", "state:x", r"C:\x\media.mp4:data",
           "NUL", "aux.json", "conin$.txt", "ConOUT$", "COM0.log", "COM¹.mp4", "LPT².txt",
           r"C:\Lpt3 .txt", r"C:\PRN\foo", "a\x00b", "a*b", "a?b", 'a"b', "a|b", "a<b")


def nt(entries, cwd=r"C:\repo"):
    return SimpleNamespace(name="nt", fsdecode=os.fsdecode, getcwd=Mock(return_value=cwd),
                           lstat=Mock(side_effect=entries))


class WindowsPathTests(unittest.TestCase):
    def test_spelling_and_rejection_before_io(self):
        fake = nt(AssertionError)
        with patch.object(_paths, "os", fake):
            for name in SHARES + INVALID:
                with self.subTest(name=name):
                    self.assertFalse(_paths.valid_windows_spelling(name))
                    self.assertFalse(_paths.windows_path_ok(name))
        fake.lstat.assert_not_called()
        fake.getcwd.assert_not_called()
        for name in (".", ".agent-extensions", "folder/a.b", "C:/", r"C:\Users\A B\x.json",
                     r"x:\项目\.state", "control", "com11.txt", "auxiliary.wav"):
            self.assertTrue(_paths.valid_windows_spelling(name), name)

    def test_cross_platform_prefix_and_local_posix_names(self):
        fake = SimpleNamespace(name="posix", fsdecode=os.fsdecode)
        with patch.object(_paths, "os", fake):
            for name in SHARES:
                self.assertTrue(_paths.has_network_path_prefix(name))
                self.assertFalse(_paths.windows_path_ok(name))
            for name in ("demo/NUL.wav", "a:b", "../.dot", "/tmp/document.", "/a/b"):
                self.assertTrue(_paths.windows_path_ok(name))

    def test_link_metadata(self):
        self.assertTrue(_paths.is_link(LINK))
        self.assertTrue(_paths.is_link(JUNCTION))
        self.assertFalse(_paths.is_link(FILE))
        self.assertFalse(_paths.is_link(DIR))

    def test_ancestor_walk_stops_at_redirection_or_denial(self):
        for unsafe in (JUNCTION, LINK, FILE, PermissionError()):
            fake = nt([DIR, unsafe, AssertionError])
            with self.subTest(unsafe=unsafe), patch.object(_paths, "os", fake):
                self.assertFalse(_paths.windows_path_ok(r"C:\repo\clip.wav"))
                self.assertEqual([c.args[0] for c in fake.lstat.call_args_list], [
                    PureWindowsPath("C:/"), PureWindowsPath(r"C:\repo"),
                ])
        with patch.object(_paths, "os", nt([DIR, DIR, JUNCTION])):
            self.assertFalse(_paths.windows_path_ok("clip.wav"))

    def test_missing_tail_not_missing_drive_and_relative_paths(self):
        with patch.object(_paths, "os", nt([DIR, DIR, FileNotFoundError(), AssertionError])):
            self.assertTrue(_paths.windows_path_ok(r"new\child"))
        with patch.object(_paths, "os", nt([FileNotFoundError()])):
            self.assertFalse(_paths.windows_path_ok(r"E:\missing"))
        fake = nt([DIR, DIR, FILE])
        with patch.object(_paths, "os", fake):
            self.assertTrue(_paths.windows_path_ok("clip.wav"))
            self.assertEqual(fake.lstat.call_args.args[0], PureWindowsPath(r"C:\repo\clip.wav"))
        with patch.object(_paths, "os", nt(AssertionError, cwd=r"\\host\share")):
            self.assertFalse(_paths.windows_path_ok("clip.wav"))

    def test_raw_media_path_before_pathlib_normalization(self):
        parser = argparse.ArgumentParser()
        perception.register(parser.add_subparsers(required=True))
        with patch.object(Path, "resolve", side_effect=AssertionError), \
                patch.object(Path, "is_symlink", side_effect=AssertionError):
            for argv in (["inspect", "///invalid/clip.wav"],
                         ["listen", "sample.wav", "--output", "///invalid/out"]):
                args = parser.parse_args(["perception", *argv])
                self.assertEqual(args.handler(args)["exit_code"], 2)
            with self.assertRaises(perception.MediaError):
                perception.inspect_media("///invalid/clip.wav")

    def test_media_rejects_unsafe_spellings_and_path_entries_before_lookup(self):
        with patch.object(Path, "resolve", side_effect=AssertionError), \
                patch.object(Path, "is_file", side_effect=AssertionError), \
                patch.object(Path, "is_symlink", side_effect=AssertionError), \
                patch.object(perception.os, "get_exec_path", return_value=list(SHARES)):
            with self.assertRaises(perception.MediaError):
                perception._tool("ffmpeg")
            for share in SHARES:
                with self.subTest(share=share), self.assertRaises(perception.MediaError):
                    perception._local(Path(share))


if __name__ == "__main__":
    unittest.main()
