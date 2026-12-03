import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
CRLF_CHECKER = REPO_ROOT / "TemplateRepo" / "scripts" / "check-crlf.ps1"
CRLF_SOURCE = (
    b"namespace CrlfExample\r\n"
    b"{\r\n"
    b"    public sealed class CrlfSource\r\n"
    b"    {\r\n"
    b"    }\r\n"
    b"}\r\n"
)


class CheckCrlfTests(unittest.TestCase):
    def setUp(self):
        self.pwsh = shutil.which("pwsh")
        self.git = shutil.which("git")
        if self.pwsh is None or self.git is None:
            self.skipTest("Git and PowerShell 7 are required.")

    def initialize_repository(self, root):
        subprocess.run(
            [self.git, "init", "--quiet", str(root)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [self.git, "-C", str(root), "config", "core.autocrlf", "false"],
            check=True,
            capture_output=True,
        )

    def track_source(self, root, relative_path, content):
        path = root / relative_path
        path.write_bytes(content)
        subprocess.run(
            [self.git, "-C", str(root), "add", "--", relative_path],
            check=True,
            capture_output=True,
        )
        return path

    def run_checker(self, root):
        return subprocess.run(
            [self.pwsh, "-NoProfile", "-File", str(CRLF_CHECKER)],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_accepts_crlf_in_unicode_path_without_modifying_bytes(self):
        with tempfile.TemporaryDirectory(prefix="blas1-crlf-") as directory:
            root = Path(directory)
            self.initialize_repository(root)
            source_path = self.track_source(
                root,
                "中文 CrlfSource.cs",
                CRLF_SOURCE,
            )
            accepted = self.run_checker(root)

            self.assertEqual(
                accepted.returncode,
                0,
                accepted.stdout + accepted.stderr,
            )
            self.assertEqual(source_path.read_bytes(), CRLF_SOURCE)

    def test_rejects_each_invalid_line_ending_without_modifying_bytes(self):
        cases = {
            "lf": b"class LfSource\n{\n    int value = 1;\n}\n",
            "lone_cr": b"class LoneCrSource\r{\r    int value = 1;\r}\r",
            "mixed": b"class MixedSource\r\n{\r\n    int value = 1;\n}\r\n",
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory(prefix="blas1-crlf-") as directory:
                    root = Path(directory)
                    self.initialize_repository(root)
                    valid_path = self.track_source(
                        root,
                        "ValidSource.cs",
                        CRLF_SOURCE,
                    )
                    source_name = f"无效_{name}.cs"
                    source_path = self.track_source(root, source_name, content)
                    expected_bytes = {
                        valid_path.name: CRLF_SOURCE,
                        source_path.name: content,
                    }

                    rejected = self.run_checker(root)

                    self.assertEqual(
                        rejected.returncode,
                        1,
                        rejected.stdout + rejected.stderr,
                    )
                    self.assertIn(
                        source_path.name,
                        rejected.stdout + rejected.stderr,
                    )
                    self.assertEqual(
                        {
                            path.name: path.read_bytes()
                            for path in root.glob("*.cs")
                        },
                        expected_bytes,
                    )


if __name__ == "__main__":
    unittest.main()
