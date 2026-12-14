"""Pinned official downloads for the two supported native Zotero runtimes.

Only the listed files are copied. The first path is the CLI entry point.
Digests come from npm dist.integrity, Google's CLI installer manifests and
the DeepSeek Harness runtime wheel's PyPI SHA-256, respectively.
"""

from dataclasses import dataclass
import platform
import sys


@dataclass(frozen=True)
class Package:
    version: str
    url: str
    digest: str
    size: int
    prefix: str
    files: tuple[str, ...]


PACKAGES = {
    ("darwin", "codex"): Package(
        "0.177.4",
        "https://registry.npmjs.org/@openai/codex/-/codex-0.177.4-darwin-arm64.tgz",
        "de84cb9988bdea8f3674015ac5dc63d24d5cb18d49c3889fe78688ad8501d6b13951634fbff98bcc2416f51e078ec564b803a7e0f525b58738d4824c0c187ff5",
        141431477,
        "package/vendor/aarch64-apple-darwin/",
        (
            "bin/codex",
            "bin/codex-code-mode-host",
            "codex-path/rg",
            "codex-package.json",
        ),
    ),
    ("darwin", "claude"): Package(
        "2.1.346",
        "https://registry.npmjs.org/@anthropic-ai/claude-code-darwin-arm64/-/claude-code-darwin-arm64-2.1.346.tgz",
        "cb948d5363728c967742c9b2f7095ac517b6402d23d44b0433d2999f331e0927a1552cc20dbd2d3f573d2ce5b5809d61864ccf0e79d34164805e4ab5d2eb7fa6",
        149868428,
        "package/",
        ("claude", "LICENSE.md"),
    ),
    ("darwin", "antigravity"): Package(
        "1.5.30",
        "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.30-6546581994995712/darwin-arm/cli_mac_arm64.tar.gz",
        "e6fcb2c45c73fb3865dd7e15c41a42d93c2d20133dd99899f74e369f9e2580a40cd42b231c047948e2d41aef7400808a6a64b65002a321a5ae330f6c64c039c6",
        97826582,
        "",
        ("antigravity",),
    ),
    ("darwin", "deepseek"): Package(
        "0.2.3a3",
        "https://files.pythonhosted.org/packages/c2/68/bfe3c9333fa66e21ebba827e1abd18607258efc77b589fc6b79b10333982/deepseek_harness_runtime_bin-0.2.3a3-py3-none-macosx_14_0_arm64.whl",
        "1f4832a6552b438e8204c0e4165b8f49531a9b9e4637c75271f6901ed6d41315",
        93886285,
        "deepseek_harness_runtime/",
        (
            "runtime/deepseek-harness-sdk-runtime-macos-arm64",
            "runtime/deepseek-harness-sdk-runtime-macos-arm64-rg",
            "runtime/deepseek-harness-sdk-runtime-macos-arm64-spawn-helper",
            "runtime/macos-arm64/downloads.json",
            "deepseek-harness-runtime.json",
        ),
    ),
    ("win32", "codex"): Package(
        "0.177.4",
        "https://registry.npmjs.org/@openai/codex/-/codex-0.177.4-win32-x64.tgz",
        "0d8b300c6fffe45e84d7f6b9835eb2999579971e7fcdd862634b48306aa3da660e0f6fcb3b7ff29ae6ea8cffc715d31f62fdcbc77d2662bcfc171fd8b1c2fe76",
        165918406,
        "package/vendor/x86_64-pc-windows-msvc/",
        (
            "bin/codex.exe",
            "bin/codex-code-mode-host.exe",
            "codex-path/rg.exe",
            "codex-package.json",
            "codex-resources/codex-command-runner.exe",
            "codex-resources/codex-windows-sandbox-setup.exe",
        ),
    ),
    ("win32", "claude"): Package(
        "2.1.346",
        "https://registry.npmjs.org/@anthropic-ai/claude-code-win32-x64/-/claude-code-win32-x64-2.1.346.tgz",
        "96c7d02dc0dd08d795c75828f17cfbbbcb9b8be77df70754bc510aa23d83218d80b290974af41ee13d53475c29d66870dc5836549eec6c6a423ee374f9699055",
        158210331,
        "package/",
        ("claude.exe", "LICENSE.md"),
    ),
    ("win32", "antigravity"): Package(
        "1.5.30",
        "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.30-6546581994995712/windows-x64/cli_windows_x64.exe",
        "734b2590ffa9b23b9f8a0e8328d9a74ed0daa9f46e6552c3abdc945827365235e4323d7d4d782c8e748d4653cba4763bef5b29c881c62e7022b2cf5ccee4d31d",
        300578048,
        "",
        ("agy.exe",),
    ),
    ("win32", "deepseek"): Package(
        "0.2.3a3",
        "https://files.pythonhosted.org/packages/43/ea/e05ed607d6a5691f316667dc8b146d483beb609b8190bc6b9bfc1182fc5a/deepseek_harness_runtime_bin-0.2.3a3-py3-none-win_amd64.whl",
        "34808da45bcb777d6b2110ece225d074f0a0d8312a89e5740306ae4a2cfa9991",
        89288861,
        "deepseek_harness_runtime/",
        (
            "runtime/deepseek-harness-sdk-runtime-win-x64.exe",
            "runtime/deepseek-harness-sdk-runtime-win-x64-rg.exe",
            "runtime/win-x64/downloads.json",
            "deepseek-harness-runtime.json",
        ),
    ),
}


def package_for(kind: str) -> Package | None:
    machine = platform.machine().lower()
    if (sys.platform == "darwin" and machine == "arm64") or (
        sys.platform == "win32" and machine in {"amd64", "x86_64"}
    ):
        return PACKAGES.get((sys.platform, kind))
    return None
