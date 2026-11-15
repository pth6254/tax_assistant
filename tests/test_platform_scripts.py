"""The ops and dev scripts run on WSL, Linux and macOS: host detection, Ollama address and portable commands."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "ops/lib/platform.sh"
SCRIPTS = sorted((ROOT / "ops").glob("*.sh")) + sorted((ROOT / "dev").glob("*.sh")) + [LIB]


def run(snippet, *, cwd, env=None, path_prefix=None):
    environment = {k: v for k, v in os.environ.items()
                   if k not in ("TAX_PLATFORM", "COMPOSE_FILE", "OLLAMA_WINDOWS_IP", "TAX_VENV")}
    environment.update(env or {})
    if path_prefix:
        environment["PATH"] = f"{path_prefix}:{environment['PATH']}"
    return subprocess.run(["bash", "-c", f'source "{LIB}"; {snippet}'], cwd=cwd, env=environment,
                          capture_output=True, text=True)


@unittest.skipUnless(os.name == "posix", "Requires bash")
class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tax-platform-")
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def proc_version(self, text):
        path = self.dir / "version"
        path.write_text(text, encoding="utf-8")
        return {"TAX_PROC_VERSION": str(path)}

    def fake(self, name, body):
        bin_dir = self.dir / "bin"
        bin_dir.mkdir(exist_ok=True)
        tool = bin_dir / name
        tool.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        tool.chmod(0o755)
        return str(bin_dir)

    def test_wsl_uses_the_windows_gateway(self):
        bin_dir = self.fake("ip", 'echo "default via 172.29.16.1 dev eth0 proto kernel"')
        env = self.proc_version("Linux version 6.6.87.2-microsoft-standard-WSL2")
        result = run("tax_platform; ollama_container_address; ollama_probe_url", cwd=self.dir, env=env,
                     path_prefix=bin_dir)
        self.assertEqual(result.stdout.split(), ["wsl", "172.29.16.1", "http://172.29.16.1:11434"], result.stderr)

    def test_wsl_without_a_route_fails_loudly(self):
        bin_dir = self.fake("ip", "exit 0")
        env = self.proc_version("Linux version 6.6 microsoft-standard-WSL2")
        result = run("export_ollama_address", cwd=self.dir, env=env, path_prefix=bin_dir)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Windows 호스트 IP", result.stderr)

    def test_linux_and_mac_reach_the_host_ollama_through_host_gateway(self):
        for platform in ("linux", "mac"):
            with self.subTest(platform=platform):
                result = run("ollama_container_address; ollama_probe_url; ollama_pull_hint m", cwd=self.dir,
                             env={"TAX_PLATFORM": platform})
                self.assertEqual(result.stdout.splitlines(),
                                 ["host-gateway", "http://127.0.0.1:11434", "ollama pull m"], result.stderr)

    def test_plain_linux_is_detected_without_wsl_marker(self):
        result = run("tax_platform", cwd=self.dir, env=self.proc_version("Linux version 6.8.0-generic"))
        self.assertEqual(result.stdout.strip(), "mac" if os.uname().sysname == "Darwin" else "linux")

    def test_ollama_service_is_switched_on_by_compose_file_in_env(self):
        (self.dir / ".env").write_text("A=1\nCOMPOSE_FILE=docker-compose.yml:docker-compose.ollama.yml\n",
                                       encoding="utf-8")
        result = run("ollama_in_compose && echo yes; ollama_probe_url; ollama_pull_hint m", cwd=self.dir,
                     env=self.proc_version("microsoft WSL2"))
        self.assertEqual(result.stdout.splitlines(),
                         ["yes", "http://127.0.0.1:11434", "docker compose exec ollama ollama pull m"])

    def test_an_exported_address_is_kept(self):
        result = run("export_ollama_address; echo $OLLAMA_WINDOWS_IP", cwd=self.dir,
                     env={"TAX_PLATFORM": "linux", "OLLAMA_WINDOWS_IP": "10.0.0.5"})
        self.assertEqual(result.stdout.strip(), "10.0.0.5")

    def test_checksums_work_with_either_tool(self):
        (self.dir / "a.dump").write_text("data", encoding="utf-8")
        result = run("tax_sha256 a.dump > SUMS && tax_sha256_check SUMS && echo ok", cwd=self.dir)
        self.assertEqual(result.stdout.strip(), "ok", result.stderr)
        (self.dir / "a.dump").write_text("changed", encoding="utf-8")
        self.assertNotEqual(run("tax_sha256_check SUMS", cwd=self.dir).returncode, 0)

    @unittest.skipUnless(Path("/usr/bin/shasum").exists(), "needs shasum")
    def test_checksums_fall_back_to_shasum_like_macos(self):
        only = self.dir / "only"
        only.mkdir()
        (only / "shasum").symlink_to("/usr/bin/shasum")
        (self.dir / "a.dump").write_text("data", encoding="utf-8")
        result = subprocess.run(["/bin/bash", "-c", f'source "{LIB}"; tax_sha256 a.dump > SUMS && '
                                 'tax_sha256_check SUMS && echo ok'], cwd=self.dir,
                                env={"PATH": str(only)}, capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "ok", result.stderr)

    def test_python_prefers_the_project_venv(self):
        venv = self.dir / ".venv/bin"
        venv.mkdir(parents=True)
        (venv / "python").write_text("#!/bin/sh\n", encoding="utf-8")
        (venv / "python").chmod(0o755)
        self.assertEqual(run("tax_python", cwd=self.dir).stdout.strip(), ".venv/bin/python")


class PortabilityTests(unittest.TestCase):
    """macOS ships bash 3.2 and BSD tools; keep Linux-only commands inside ops/lib/platform.sh."""

    LINUX_ONLY = {r"\bsha256sum\b": "tax_sha256", r"xargs\s+-r": "a while-read loop", r"\bip -4 route\b":
                  "ollama_container_address", r"readlink -f": "cd && pwd", r"sed -i\b": "a temp file"}
    BASH4 = (r"declare -A", r"\bmapfile\b", r"\breadarray\b", r"\$\{\w+,,\}", r"\$\{\w+\^\^\}")

    def test_scripts_use_the_portable_helpers(self):
        for script in SCRIPTS:
            if script == LIB:
                continue
            text = script.read_text(encoding="utf-8")
            for pattern, instead in self.LINUX_ONLY.items():
                with self.subTest(script=script.name, pattern=pattern):
                    self.assertIsNone(re.search(pattern, text), f"use {instead}")

    def test_scripts_avoid_bash4_only_syntax(self):
        for script in SCRIPTS:
            text = script.read_text(encoding="utf-8")
            for pattern in self.BASH4:
                with self.subTest(script=script.name, pattern=pattern):
                    self.assertIsNone(re.search(pattern, text))

    def test_ops_scripts_are_committed_executable(self):
        # The docs run them as ./ops/up.sh; on Linux and macOS that needs the bit stored in Git, and the
        # shared helper must be committed at all (a Python "lib/" ignore rule once kept it out).
        listing = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "ops"], capture_output=True, text=True)
        if listing.returncode != 0 or not listing.stdout:
            self.skipTest("not a git checkout")
        modes = {line.split("\t")[1]: line.split()[0] for line in listing.stdout.splitlines()}
        self.assertIn("ops/lib/platform.sh", modes)
        for path, mode in modes.items():
            if path.endswith(".sh") and not path.startswith("ops/lib/"):
                with self.subTest(path=path):
                    self.assertEqual(mode, "100755", "git add --chmod=+x " + path)

    @unittest.skipUnless(os.name == "posix", "Requires bash")
    def test_scripts_parse(self):
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
