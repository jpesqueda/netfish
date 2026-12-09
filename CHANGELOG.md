# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Semantic Versioning](https://semver.org/lang/es/).

## [Unreleased]

## [0.1.0] - 2026-12-09

Primera versión publicada como **Netfish**.

### Añadido
- Testbed YAML con `%ENV{}`, `%KEYRING{}` y `%ASK{}`.
- Conexiones Netmiko, Scrapli y mock (`Device.connect/execute/configure`).
- Parsers nativos Pydantic para IOS-XE, Arista EOS y F5 (TTP), con Genie como respaldo.
- `device.learn()` (interface, platform, pool), snapshots y diff.
- Runner tipo aetest con reportes HTML, JUnit y JSON.
- Plugin de pytest (`--testbed`, `connect`, `nf_device`).
- CLI `netfish` (alias `nf`): list, parse, exec, learn, diff, run.
