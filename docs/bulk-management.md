# Bulk management (0.3.3)

Four independent actions, for one device or for hundreds:

| Action | In the editor | In exports | In the workspace | Evidence |
|---|---|---|---|---|
| **Hide** | not drawn | left out | kept | kept |
| **Remove** | not drawn | left out | listed as removed, restorable | kept |
| **Exclude** | drawn, with a mark | left out of the chosen formats | kept | kept |
| **Restore** | takes the three marks away | | | |

None of them deletes evidence: `topology_original.json` keeps every discovered device.

## Example: 500 devices, 350 of them phones and access points

```powershell
netfish topology bulk hide --workspace HQ --category access-point,ip-phone --dry-run
netfish topology bulk hide --workspace HQ --category access-point,ip-phone
#   total 500, visible 150, hidden 350
netfish topology export --workspace HQ -F vsdx,drawio,xlsx
```

In the editor: tick *Access Points* and *IP Phones* under **Categories**, press **Hide**.
One undo (Ctrl+Z) brings the 350 back. Removing shows the affected devices and links first
and offers to hide instead.

## Choosing devices

`--category`, `--family`, `--vendor`, `--role`, `--model`, `--site`, `--group`,
`--hostname`, `--subnet`, `--depth`. Values are repeatable or comma-separated and accept
`*` and `?`. Several filters must all match; several values of one filter are alternatives.
`--device ID` names devices instead. Without any filter the command is an error: it never
means "everything" (except `restore`, which then restores all).

## Lasting rules

`--persistent` (or *Hide also applies to later discoveries* in the editor) stores the
condition, not only the devices: access points found next month are hidden too. A mark on a
single device wins over a rule, so one phone of a hidden category can stay visible.

## Views

A view chooses what is drawn without marking devices.

```powershell
netfish topology views --workspace HQ                                  # list
netfish topology views --workspace HQ --save "Core" --include-role core
netfish topology export --workspace HQ --view "Core" -F vsdx
netfish diagram --snapshot PRE --view infrastructure-only -F html
```

Built in: `complete`, `infrastructure-only`, `campus`, `data-center`, `routing-only`,
`wireless`, `endpoints-only`, `no-endpoints`.

Links whose device is not exported are left out too: no format gets a dangling link.
