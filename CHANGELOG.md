# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Semantic Versioning](https://semver.org/lang/es/).

## [Unreleased]

### Añadido
- Features `routing`, `bgp`, `ospf`, `vlan`, `arp` y `acl` para `device.learn()`
  en IOS-XE/IOS y EOS (parsers nativos) y NX-OS (parsers de Genie).
- Parsers nativos IOS-XE compatibles con Genie: `show ip route`, `show ip bgp summary`,
  `show ip ospf neighbor`, `show vlan brief`, `show ip arp` y `show access-lists`.
- Parsers nativos EOS: `show ip route`, `show ip bgp summary`, `show ip ospf neighbor`,
  `show vlan`, `show ip arp` y `show ip access-lists`.
- `Feature.learn(outputs=...)` usa los parsers de Genie cuando no hay parser nativo.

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
