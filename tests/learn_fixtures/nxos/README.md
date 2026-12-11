# NX-OS sample outputs

Hand-written samples in the documented NX-OS 9.x format (not captured from a production
device). The parsers in `src/netfish/parsers/nxos/` are checked against them, and,
when Genie is installed, `tests/test_nxos_native.py` checks that every feature built from
the native parsers equals the one built from Genie's parsers on the same text.

To raise the evidence level, add sanitized captures from real devices next to these files
(`<feature>_<platform>_<release>.txt`) and a test case for each.
