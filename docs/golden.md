# Golden snapshots

A golden snapshot is a named, verified baseline of a known-good state ("core as of the
last audit"). Compare any later snapshot with it, offline:

```powershell
netfish golden create core-2026Q4 --change CHG12345 -d "after the Q4 audit"   # latest POST
netfish golden create core-2026Q4 --from CHG12345\Pre_Checks --overwrite
netfish golden list
netfish golden compare core-2026Q4 --change CHG20001          # latest POST of another change
netfish golden compare core-2026Q4 -s snapshots\today --json result.json
netfish golden export core-2026Q4 --to C:\share\              # core-2026Q4.golden.zip
netfish golden import C:\share\core-2026Q4.golden.zip --name core-ref
netfish golden delete core-ref --yes
```

The store is `--store DIR`, else `$NETFISH_GOLDEN_DIR`, else `~/.netfish/golden`. Each
golden is `<store>/<name>/golden.json` (description, creation time, source snapshot ID,
path and status, devices) plus `<store>/<name>/snapshot/`, a regular checksummed netfish
snapshot.

Safety rules:

- a golden is only created from a snapshot that passes its integrity check and whose
  capture is complete (`SUCCESS`); `--allow-partial` accepts an incomplete one on purpose;
- an existing golden is replaced only with `--overwrite`, atomically; a directory in the
  store that is not a golden is never touched;
- `compare` uses the same engine and exit codes as `netfish compare` (0 no changes,
  1 changes, 3/4 when data is missing);
- `import` refuses archives with absolute paths, `..`, drive letters, links or device
  entries, more than 20,000 entries or more than 1 GiB uncompressed, and accepts the
  golden only if its snapshot passes the integrity check (a tampered file is rejected);
- `delete` asks for confirmation on a terminal and needs `--yes` otherwise.
