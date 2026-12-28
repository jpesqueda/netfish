# Topology workspace (0.3.3)

`netfish topology discover` writes a project folder:

```text
HQ/
  Topology_Checks/   the snapshot (raw and parsed evidence)
  Topology/          topology.json and the diagrams asked with -F
  Discovery/         Inventory.csv, Discovery.json, Access_Status.json, Collection_Plan.json
  Workspace/         topology_original.json, topology_workspace.json, topology_final.json,
                     change_history.json, positions.json, views.json, Archive/
  Editor/            Topology_Editor.html
  Exports/           netfish topology export
  Logs/
```

Files without content are not written (for example `change_history.json` before the first
change). `--no-workspace` keeps the 0.3.2 behavior (snapshot and `Topology/` only).

| File | Responsibility |
|---|---|
| `topology_original.json` | what the evidence says; no edit writes it |
| `topology_workspace.json` | the edits: changed fields, manual devices and links, marks, rules, views, positions, groups, history |
| `topology_final.json` | original + edits, for other tools |

The workspace stores the SHA-256 of the original. netfish refuses to load it when the
original was changed by hand.

## Updating with a new discovery

```powershell
netfish topology update --workspace HQ -t testbed.yaml
netfish topology update --workspace HQ --snapshot CHG7\Post_Checks
```

Edits, positions, manual objects, views and rules are kept. Devices are matched by serial
number, then chassis ID / MAC, then hostname **plus** address or neighbor port; a hostname
or an address alone is reported as a conflict and never merged. The previous original goes
to `Archive/`.

| Discovery status | Meaning |
|---|---|
| `OBSERVED` | in the latest evidence |
| `STALE` | a device that used to report it was collected again and no longer does |
| `NOT_OBSERVED` | nothing collected this time could have seen it |
| `DOCUMENTED` | added by hand |

None of them means "disconnected". New devices are placed in free space; the others do not
move.

## History

Every change records number, time, origin (editor, CLI, discovery), objects, previous and
new value, and the optional `--reason`. It is in `change_history.json` and in the *Change
History* sheet of Excel.

## Compatibility

Topology JSON files of 0.3.2 (schema 1) open directly; new fields are derived from what
they contain. A file from a newer netfish is refused instead of being read partially.
