# Platform compatibility matrix (0.3.2)

| Area | Windows 10/11 | Linux | macOS | Notes |
|---|---|---|---|---|
| Core (snapshots, compare, reports, parsers) | expected | tested (CI and this release) | expected | pure Python, no WSL/Docker/pyATS |
| Genie-derived parsers | expected | tested | expected | no Genie install needed |
| NTC templates (`[ntc]`) | expected | tested (ntc-templates 9.4.1) | expected | textfsm is pure Python |
| Optional Genie backend (`[genie]`) | not supported upstream | not tested in 0.3.2 | not tested in 0.3.2 | genieparser needs pyATS, which does not support Windows |
| SSH (`[ssh]`, `[netmiko]`) | expected | tested in 0.3.x | expected | |
| Interactive mode (`[interactive]`) | expected | tested | expected | Rich only, no Textual |

"Tested" means the automated test suite ran on that OS; "expected" means the code
avoids OS-specific APIs (paths through `pathlib`, no `fork`, UTF-8 file I/O) but the
0.3.2 release was **not** run on that OS before publishing. Python 3.10 to 3.13 are
declared; 0.3.2 was tested locally on Linux with Python 3.10 and 3.13 (with and without NTC Templates); the CI runs Windows and Linux with 3.10 to 3.13. Run `python -m pytest` on the target to
confirm.

Network platforms: IOS-XE has the widest coverage (see
[supported-commands.md](supported-commands.md)); IOS, NX-OS, EOS, JunOS, F5 and the
others keep the 0.3.1 coverage in [support-matrix.md](support-matrix.md).
