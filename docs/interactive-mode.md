# Netfish interactive mode

Run `netfish` (or `nf`) from PowerShell, CMD or any interactive terminal.

## Four operations

1. **Create Snapshot** — enter one host or a host file, credentials, collection
   mode, optional configuration backup, output directory and label.
   Custom Commands runs only the file's commands, apart from identification and
   explicitly requested configuration backup; Default mode adds the interface
   and platform models. Default mode also accepts an optional command file.
   Platform detection is automatic for hosts without platform information.
   Fifty workers are used by default in this menu. The password is not retained
   in session state.
2. **Compare Snapshots** — compare two verified snapshot directories or
   manifest.json files, or compare against a labeled GOLDEN snapshot (which
   must have a complete capture). Change ID is an optional browse filter for
   legacy captures, not a requirement. Export HTML, TXT/CSV, or skip.
3. **Network Diagrams & Topology** — discover a seed IP or a host file
   (seed-only, read-only), or use existing snapshots offline; edit project
   workspaces and export the topology, including Visio and Excel.
   For offline physical links, collect CDP/LLDP neighbor details in the
   snapshot; interfaces alone do not prove neighbor relationships.
4. **Parser Tools** — list, find, test, assess command coverage, or reparse an
   existing snapshot, with no network collection.

B returns to the previous menu, Q exits. Cancel the current operation with
Ctrl+C. No report menu is needed; reports are exported after comparison.

## Standalone snapshot CLI

```powershell
netfish snapshot -hf "D:\\Cisco - DevNet\\hosts.txt" -u admin --label PRE -f interface platform -w 50
netfish snapshot -hf "D:\\Cisco - DevNet\\hosts.txt" -u admin --label POST -cf commands.txt --no-auto-learn
netfish snapshot -hf hosts.txt -u admin --label GOLDEN -cf commands.txt
```

A unique directory is written under `<output>/snapshots/`, and the label is
stored in its manifest. Without a label the UTC timestamp is used. Existing
`pre`, `post`, `golden`, `report`, `validate` and advanced CLI workflows
remain available for existing scripts; they are no longer separate interactive
menu entries.

## Module responsibilities

- `interactive/app.py`: main loop and dispatch
- `interactive/snapshots.py`: source, settings, confirmation, execution
- `interactive/comparison.py`: verified comparison, summary, export
- `interactive/topology.py`: discovery, workspace editor, exports
- `interactive/parsers.py`: offline parser operations
- `interactive/common.py`: safe per-operation credentials, CLI adapter, path handling
- `interactive/ui.py`: terminal I/O, optional Rich rendering
