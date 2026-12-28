# Upgrading from 0.3.2 to 0.3.3

```powershell
py -m pip install --upgrade netfish
```

Commands, options, profiles, snapshots and topology JSON files of 0.3.2 keep working.
What changes for you:

1. **Excel sheets of `diagram` / `topology discover`** have new names: *Summary* is
   *Overview*, *Interface Details* is *Interfaces*, *Port-channels* is *Port Channels*, and
   *Cross-Device Validation* and *Topology Findings* are together in *Findings*. Scripts
   that read them by name need updating.
2. **`netfish topology discover` writes more folders** next to `Topology/`: `Discovery/`,
   `Workspace/` and `Editor/`. `--no-workspace` turns them off.
3. **Interactive menu [10]** was reorganized: 1 seed, 2 host list, 3 testbed, 4 from
   snapshots, 5 editor, 6 update, 7 export, 8 inventory, 9 credential profiles. `Q` returns
   to the main menu there instead of leaving netfish. Scripts that feed answers by position
   need updating.
4. **Credentials in a testbed**: a discovery used the credentials of the first device for
   every device of the testbed. Each device now uses its own. If only the first one had
   them, add them to the others or to the testbed's `credentials:`.
5. **Topology JSON is schema 2.** 0.3.3 reads schema 1; 0.3.2 does not read schema 2.
6. **OSPF / EIGRP neighbors on /30 and /31 links** are matched with the CDP/LLDP neighbor of
   the same interface, so one device no longer appears twice (by name and by router ID).
7. `--name` of an export must be a file name; folders in it are refused (use `--dest`).

Existing topologies become a workspace with
`netfish topology edit --topology Topology\topology.json --dest PROJECT`.

To go back: `py -m pip install "netfish==0.3.2"`. Snapshots taken with 0.3.3 are readable;
re-create topology JSON files from the snapshot.
