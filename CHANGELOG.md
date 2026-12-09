# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Semantic Versioning](https://semver.org/lang/es/).

## [Unreleased]

### Añadido
- `netfish.session`: sesiones CLI con máquina de estados (estilo Unicon, diseño propio):
  detección de prompt, `enable`/`disable`/`goto`, diálogos (`Dialog`, `Statement`),
  detección de errores, paginado, `learn_hostname`.
- Backend `native` sobre SSH (Paramiko, extra `ssh`) o Telnet propio (sin `telnetlib`),
  con consola por terminal server (`console: true`).
- `Device.reload()` con respuestas automáticas y reconexión (consola o SSH).
- Conexiones HA con `a`/`b`: roles activo/standby y `Device.switchover()`.
- `Device.execute(..., reply=...)`, `Device.state`, `Device.reconnect()`, `connect(retries=)`.
- Sesión con estados también sobre Netmiko (`reply=`, `enable()`, `reload()`).
- Mock con `simulate`: equipo y chasis HA simulados para probar todo sin red.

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
