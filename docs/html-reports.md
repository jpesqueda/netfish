# HTML report (version 2)

`netfish report -F html` (or `post --report html`) writes one HTML file that works
offline and can be attached to a change ticket.

## Safety

* No CDN or remote resources: CSS and the script are inline.
* `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:;
  script-src 'sha256-…'; base-uri 'none'; form-action 'none'`. Only the report's own
  script runs, identified by its SHA-256 hash; there are no inline event handlers and no
  `eval`.
* Every value from devices, snapshots, configurations and validation files is
  HTML-escaped, so command output can never run as HTML or JavaScript.
* Device data is not embedded as JSON in the script; it is rendered as escaped HTML.
* Secrets are masked as in every other format; `--sanitize` also replaces hostnames,
  addresses and serial numbers.

Expanding and collapsing uses native `<details>` elements and works without JavaScript.
The script only adds search, filters, expand/collapse all, the diff view selector and
the light/dark toggle (the default follows the operating system).

## Contents

1. **Executive summary**: activity (change ID), PRE and POST capture status, validation
   coverage and the overall activity status, followed by separate counter groups:
   devices by status, validation results by status, changes (total, expected, by scope:
   feature / command / config) and collection errors. Device, validation and change
   counts are never added together.
2. **Activity tree**: one expandable node per device, with its status, platform, model
   and address. Inside: *Device Information* (identity, discovery method, enabled
   capabilities, collection error, skipped items), one node per learned feature with
   one node per changed object (for example an interface) and the validation results of
   that feature, *RAW Commands* and *Configuration*.
3. Snapshots, snapshot integrity, the device table, network health of the POST snapshot
   (informational, see below), validation (with rule coverage), every change and every
   item that could not be compared.

## Toolbar

* Search by hostname, IP, platform, model, feature or command.
* Status filter: all, only failures (FAIL, ERROR, PARTIAL, UNSUPPORTED, UNKNOWN), only
  changes, expected changes.
* Platform and hardware model filters.
* Expand all / collapse all.
* Diff view: all, side-by-side, unified, raw.

## Diff views

For a raw command captured on both sides:

* **Side-by-side**: PRE and POST lines aligned by `difflib`. Added lines are green,
  removed lines red, modified lines yellow, unchanged lines neutral.
* **Unified diff**.
* **Raw**: the PRE and POST outputs as captured.

Structured feature changes are shown as path / kind / PRE / POST rows with the same
colours; changes declared in the expected-changes file are cyan. Lines are only ever taken
from the snapshot: when a command exists on one side only, only that side is shown.
Very long outputs are cut at 5,000 lines in the diff views.

## Statuses

The page renders the shared report model, so it shows the same statuses as the JSON,
Excel and JUnit outputs. A node's status comes from, in order: the validation results for
it; a capture problem (PARTIAL, UNSUPPORTED, ERROR); an item that could not be compared;
CHANGE or EXPECTED when it changed; PASS when it was compared without changes.
`COLLECTED` (grey) marks items captured without a PRE snapshot to compare against: it is
not a PASS. A device's status is the worst status of its nodes and its connection.

The **network health** section is computed from the data in the POST snapshot with the
`netfish health` rules. It is informational and does not change the activity status;
checks without data are `UNKNOWN` or `NOT_ASSESSED`.
