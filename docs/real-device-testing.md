# Real-device test procedure (pending for 0.3.2)

**Status: not executed.** No real device or virtual lab was available while 0.3.2 was
built. Every test so far used synthetic outputs (`tests/`, `netfish.topology.synthetic`)
and the offline mock lab (`examples/lab`). This page is the procedure to run before
calling any of it verified on hardware. Results must not be claimed until it is run.

Everything below is read-only: no configuration is applied, nothing is shut down, no
failure is provoked on production equipment. Degraded-redundancy scenarios are tested
only in a lab, or by observing a maintenance window that already happens.

## Environment

* A lab (physical, CML, EVE-NG, containerlab with cEOS/NX-OSv) with at least: two core or
  distribution switches with a port-channel between them, two access switches dual-homed
  with port-channels, one routed link with OSPF, one HSRP or VRRP pair.
* A read-only account (privilege level that allows `show` commands only).
* Record platform, model, OS version and Netfish version for each run.

## Steps

1. `netfish discover -t lab.yaml` — identity and capabilities of every device.
2. `netfish topology discover -t lab.yaml -o run1 -F json,html,vsdx,drawio,xlsx`.
   Check: every cabled link appears; both ends reported → `CONFIRMED`; roles correct
   (fix with `--roles` and note what was wrong); no credential in any file
   (`grep -ri password run1` must find nothing but masked text).
3. `netfish topology validate --snapshot run1/Topology_Checks` — compare every finding with
   the real configuration; record false positives and false negatives.
4. Open the HTML (browser), the VSDX (**Microsoft Visio**) and the Draw.io file
   (diagrams.net); for Visio check Shape Data, glued connectors and saving without a
   repair prompt.
5. Change something harmless in the lab only (e.g. remove a VLAN from one side of a
   trunk), run step 3 again and confirm the finding.
6. PRE/POST cycle: `netfish pre` / `netfish post --pre ... --compare --report html,xlsx`
   with the `enterprise` profile; review the *Command comparison* section and the parser
   coverage.
7. Keep the raw outputs (with secrets masked) as new fixtures under
   `tests/fixtures/real/<platform>/<version>/` so the evidence level can be raised in
   [platform-matrix.md](platform-matrix.md).

## Report template

| Platform | Model | Version | Steps run | Links expected / found | False findings | Visio OK | Draw.io OK | Notes |
|---|---|---|---|---|---|---|---|---|
| (pending) | | | | | | | | |
