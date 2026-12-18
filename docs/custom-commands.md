# Custom Commands Mode (0.3.2)

Collect exactly the commands you list, without a profile, change ID or YAML testbed:

```
netfish pre  -hf hosts.txt -cf commands.txt -u admin
netfish post --pre ./Pre_Checks -u admin          # same hosts and commands
netfish compare --pre ./Pre_Checks --post ./Post_Checks
```

- `hosts.txt`: one host per line (`-ho h1,h2` for a few hosts, `-t testbed.yaml` also works).
- `commands.txt`: one command per line; `#` comments and blank lines are ignored.
  Only read-only commands are accepted (`show`, `display`, `get`, ...); anything that
  could change the device is rejected before connecting.
- Without `--profile`, a command file means **only those commands** (plus the
  discovery needed to identify the platform). The default features
  (`interface`, `platform`) are no longer added; models that the listed commands can
  feed are still built from their evidence (they are marked `auto`).
- With `--profile P -cf FILE` the profile runs and the file adds commands.
- Passwords are asked at run time (or taken from `--password-env` / keyring). They are
  never written to a snapshot, a log or a report.

## POST reusing PRE

`netfish post --pre DIR` with no `-ho`/`-hf`/`-t` reuses the PRE settings: testbed or
host list, profile, features, custom commands, platform hints and collection options.
The POST snapshot is written next to the PRE (`<activity>/Post_Checks`) unless `-o` is
given. Credentials are never read from the PRE: give them again. The platform and the
device identity are verified again (see [semantic-comparison.md](semantic-comparison.md)).
An existing POST is not overwritten without `--overwrite` or `--timestamp`.

## Interactive mode

`netfish` (no arguments) -> PRE offers **Default**, **Custom Commands** (asks for the
command file) and **Profile-based**; POST offers **Reuse PRE settings**, **Custom
Commands** and **Profile-based**. Every menu returns to the main menu; only `Q` quits.
