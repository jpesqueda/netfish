# Netfish

Framework de automatización y pruebas de red **tipo pyATS/Genie, 100 % nativo en
Windows 10/11**: sin WSL, Docker ni Cygwin, y sin `fcntl`, `pty` ni `termios`.
Es un diseño propio, inspirado en pyATS, que no copia su código.

| Pieza de pyATS/Genie            | En netfish                                                         |
|---------------------------------|--------------------------------------------------------------------|
| `testbed.yaml` + `%ENV{}`       | `load_testbed()` con `%ENV{}`, `%KEYRING{}` y `%ASK{}`             |
| Unicon (connect/execute/config) | `Device.connect/execute/configure` con Netmiko, Scrapli o mock     |
| `device.parse()`                | Parsers nativos Pydantic, o los de Genie como respaldo             |
| `device.learn()` (Genie Ops)    | `device.learn("bgp" \| "ospf" \| "routing" \| ...)`                  |
| `genie diff`                    | `take_snapshot()` + `compare()` / `netfish learn` + `netfish diff` |
| aetest + easypy                 | `netfish.runner` + `netfish run` (HTML, JUnit, JSON)               |
| pyATS pytest                    | plugin `pytest --testbed tb.yaml`                                  |

## Instalación

```powershell
py -m pip install netfish                 # núcleo (pydantic + PyYAML)
py -m pip install "netfish[netmiko,keyring]"
py -m pip install "netfish[ssh]"          # backend native (estados, reload, HA) por SSH
py -m pip install "netfish[all]"          # + scrapli, nornir, TTP/TextFSM, genie
```

## Testbed

```yaml
testbed:
  name: produccion
  credentials:
    default:
      username: "%ENV{NET_USER}"
      password: "%KEYRING{winnet:admin}"      # Administrador de credenciales de Windows
devices:
  R1:
    os: iosxe
    type: router
    connections:
      cli: {protocol: ssh, ip: 10.0.0.1}      # backend: netmiko (por defecto) | scrapli | mock
```

```powershell
$env:NET_USER = "admin"
py -m keyring set winnet admin                # guarda la contraseña cifrada (una sola vez)
```

Las contraseñas en texto plano se **rechazan** salvo que pases `allow_plaintext=True`
(o `--allow-plaintext`). Las credenciales se resuelven al conectar, no al cargar el
YAML, así que `%ASK{}` solo pregunta por los equipos que de verdad usas.
Plantilla completa: [`examples/testbed_real.yaml`](examples/testbed_real.yaml).

## Dispositivos

```python
from netfish import load_testbed

tb = load_testbed("testbed.yaml")
with tb["R1"] as r1:                             # connect() / disconnect()
    r1.execute("show clock")
    r1.parse("show ip interface brief")          # dict con claves compatibles con Genie
    r1.learn("platform").info                    # {'os': 'IOS-XE', 'version': '17.3.4a', ...}
    r1.configure("""
        interface Loopback99
         description creado por script
    """)

tb.connect()                                     # todos en paralelo (hilos)
tb.parallel(lambda d: d.parse("show version"))
```

Backends: **Netmiko** (Paramiko) y **Scrapli** con transporte `paramiko` (el transporte
`system` de Scrapli no funciona en Windows y se rechaza). Scrapli queda fijado a `<2026.3`
porque las versiones desde 2026.10 traen binarios nativos sin wheel para Windows.
El backend **mock** responde con salidas grabadas en `.txt` y sirve para tests y CI sin red.

## Sesiones con estados: enable, diálogos, reload, consola y HA

El backend **`native`** maneja la CLI con una máquina de estados propia (Python puro, sin
`pty`/`termios`, nativo en Windows): detecta el prompt (`disable`, `enable`, `config`,
`rommon`...), entra en enable con `enable_password`, responde preguntas del equipo,
reinicia y reconecta, y habla con consolas por terminal server (Telnet sin `telnetlib`).
SSH usa Paramiko: `pip install "netfish[ssh]"`.

```yaml
devices:
  R1:
    os: iosxe
    credentials:
      default: {username: admin, password: "%KEYRING{lab:admin}", enable_password: "%ENV{EN}"}
    connections:
      cli:                         # SSH directo
        protocol: ssh
        ip: 10.0.0.1
        backend: native
        settings: {learn_hostname: true, connect_retries: 2, connect_retry_wait: 10}
      console:                     # línea de consola en un terminal server
        protocol: telnet
        ip: ts1.lab
        port: 2003
        backend: native
        settings: {console: true, login_timeout: 90, reload_timeout: 1200}
      ha:                          # dos RPs: activo/standby
        backend: native
        settings: {console: true}
        a: {protocol: telnet, ip: ts1.lab, port: 2003}
        b: {protocol: telnet, ip: ts1.lab, port: 2004}
```

```python
from netfish.session import Dialog, Statement

r1 = tb["R1"]
r1.connect(via="console")
r1.state                                         # 'enable'
r1.disable(); r1.enable()                        # usa enable_password si la pide
r1.execute("clear counters", reply={r"\[confirm\]": "y"})
r1.execute("copy run flash:bk.cfg", reply=Dialog([
    Statement(r"Destination filename \[.*\]\?", action=""),
]), timeout=120)
r1.reload(save_config=False)                     # responde "Save?"/"[confirm]" y espera el arranque
r1.reconnect()

r1.connect(via="ha")
r1.roles                                         # {'a': 'active', 'b': 'standby'}
r1.switchover()                                  # {'a': 'standby', 'b': 'active'}
```

- **Diálogos**: `Statement(patrón, action=..., eol=, loop_continue=, reset_timer=, max_hits=)`;
  la acción puede ser texto con `{password}`/`{enable_password}` (nunca se loguean) o una función.
  Ya vienen respondidos el paginado `--More--`, el login, "Press RETURN", el setup inicial y las
  preguntas de reload/switchover.
- **Errores**: `% Invalid input` y similares lanzan `CommandError`; `error_patterns=[]` lo desactiva.
- **Timeouts**: `SessionTimeoutError` incluye la última salida recibida para depurar el patrón.
- **Plataformas**: iosxe/ios, nxos, iosxr (commit automático), eos, asa, junos, linux y una
  genérica. Se añaden con `register_platform(PlatformSpec(...))`.
- Con **Netmiko** también funcionan `reply=`, `enable()` y `reload()` (se monta la sesión sobre
  el canal de Netmiko y se vuelve a llamar a `ConnectHandler` tras el reload).
- `connect(retries=, retry_wait=)` (o `connect_retries` en el testbed) vale para cualquier backend.

Para probar todo esto sin equipos, el mock acepta `simulate`: un equipo simulado con prompt,
enable, config, `[confirm]`, reload y chasis HA (ver `examples/session_example.py`).

## learn + diff (antes/después de un cambio)

```powershell
netfish learn -t testbed.yaml -f interface bgp ospf routing -c "show running-config" -o snap_antes --change CHG12345
# ... ventana de cambio ...
netfish learn -t testbed.yaml -f interface bgp ospf routing -c "show running-config" -o snap_despues --change CHG12345
netfish diff snap_antes snap_despues --json cambios.json
```

```
=== R1 / interface: 2 change(s)
  ~ Loopback0.enabled: True -> False
  ~ Loopback0.oper_status: 'up' -> 'down'
=== R1 / platform: no changes           (uptime is excluded by default)

Overall status: CHANGE (2 compared, 0 issue(s))
```

A capture failure is never reported as "no changes": devices that did not connect,
commands or parsers that failed, and items missing on one side are listed as issues and
the result is `PARTIAL` or `ERROR`, never `PASS`. Snapshots carry SHA-256 checksums that
`diff` verifies, and an existing snapshot is not overwritten without `--overwrite`
(or use `--timestamp`). Exit codes: 0 pass, 1 changes, 2 invalid input, 3 collection
failure, 4 incomplete data, 5 internal error. See [docs/exit-codes.md](docs/exit-codes.md).

### PRE/POST change activity

```powershell
netfish pre  -hf hosts.csv -u admin --change CHG12345           # password prompted
# ... change window ...
netfish post -hf hosts.csv -u admin --change CHG12345 --compare
netfish compare --change CHG12345                               # offline, any time later
netfish reparse --snapshot CHG12345/Pre_Checks                  # rerun parsers on saved raw output
```

Add `--profile upgrade` (see `netfish profiles list`) to collect what a kind of change
needs, and `-b` to save and compare the running configuration.

Validate the POST snapshot with YAML rules and the changes you expect:

```powershell
netfish post -hf hosts.csv -u admin --change CHG12345 -r rules.yaml -e expected.yaml
netfish validate --change CHG12345 -r rules.yaml -e expected.yaml --strict   # offline
```

Declared changes are EXPECTED, other differences CHANGE (or FAIL on critical paths), and
missing data is PARTIAL, never PASS. Add `--wait-convergence` to collect again until the
validation passes (each attempt is kept). See [docs/validation.md](docs/validation.md).

Reports for the change ticket or a CI pipeline (HTML, Excel, JUnit, JSON), with secrets
masked: `netfish report --change CHG12345 -F html,xlsx,junit`. See
[docs/reports.md](docs/reports.md).

Keep known-good baselines and compare against them later:
`netfish golden create core --change CHG12345`, then
`netfish golden compare core --change CHG20001`. See [docs/golden.md](docs/golden.md).

Inventories can be TXT (`address` or `name address [platform]` per line) or CSV
(`hostname,ip,platform`), or a testbed YAML with `-t`. Everything for one change lands in
`CHG12345/` (`Pre_Checks`, `Post_Checks`, `Diffs`, `Validations`, `Reports`, `Logs`). See
[examples/change](examples/change/README.md).

Features incluidos:

| Feature    | iosxe / ios | eos | nxos         | Qué guarda                                         | Se ignora en el diff |
|------------|:-----------:|:---:|:------------:|----------------------------------------------------|----------------------|
| `interface`| ✓           | ✓   | ✓            | estado e IPv4 por interfaz                         |                      |
| `platform` | ✓           | ✓   | ✓            | modelo, versión, serie                             | `uptime`             |
| `routing`  | ✓           | ✓   | ✓            | rutas IPv4 por VRF: protocolo, AD, métrica, next hops |                   |
| `bgp`      | ✓           | ✓   | ✓            | router-id, AS local, vecinos (AS, estado, prefijos) | `up_down`           |
| `ospf`     | ✓           | ✓   | ✓            | vecinos por VRF e interfaz (estado, rol DR/BDR)    |                      |
| `vlan`     | ✓           | ✓   | ✓            | nombre, estado y puertos                           |                      |
| `arp`      | ✓           | ✓   | ✓            | IP → MAC (formato `aabb.ccdd.eeff`), interfaz, tipo |                     |
| `acl`      | ✓           | ✓   | ✓            | ACLs, tipo y entradas                              | `matches`            |
| `pool`     |             |     |              | pools de F5 LTM                                    | contadores           |

Los parsers de IOS-XE devuelven las mismas claves que Genie (un script escrito
para Genie funciona igual). NX-OS uses native parsers too (no Genie or pyATS needed, also
on Windows); see [docs/support-matrix.md](docs/support-matrix.md) for the evidence behind
each one. El modelo de cada feature es el mismo en
todas las plataformas, así se puede comparar un IOS-XE con un EOS.

```python
bgp = r1.learn("bgp")
bgp.info["vrf"]["default"]["neighbors"]["10.0.0.2"]
# {'remote_as': 65002, 'state': 'established', 'prefixes_received': 3, 'up_down': '01:45:10'}
```

Para añadir uno, crea una subclase de `netfish.ops.Feature` y regístrala con
`@register_feature` o con el entry point `netfish.features`.

## Runner de pruebas

```python
from netfish.runner import CommonSetup, CommonCleanup, Testcase, setup, test, cleanup, loop

class Conectar(CommonSetup):
    @setup
    def conectar(self, testbed):
        testbed.connect()

@loop(device=["R1", "R2"])
class InterfacesUp(Testcase):
    @test
    def habilitadas_up(self, testbed, device, steps):
        for name, i in testbed[device].learn("interface").info.items():
            with steps.start(name, continue_=True) as step:
                if i["enabled"] and i["line_protocol"] != "up":
                    step.failed("caída")

class Desconectar(CommonCleanup):
    @cleanup
    def fin(self, testbed):
        testbed.disconnect()
```

```powershell
netfish run pruebas.py -t testbed.yaml --html reporte.html --junit reporte.xml --json reporte.json
```

Resultados: PASSED, FAILED, ERRORED, SKIPPED y BLOCKED. Si falla el setup, los tests
quedan bloqueados y el cleanup se ejecuta igual. Cada sección guarda sus logs en el
reporte. También hay `--param clave=valor`, `--include` y `--exclude`, y los
decoradores `@skip_if`, `self.passed()`, `self.failed()` y `self.skipped()`.

### Con pytest

```powershell
pytest pruebas\ --testbed testbed.yaml --junitxml=reporte.xml
```

Fixtures: `testbed`, `connect("R1")` y `nf_device` con `@pytest.mark.nf_devices("R1", "R2")`.

## Parsers de Genie en Windows (opcional)

`genie.libs.parser` es Python puro y se instala en Windows, pero **no se puede importar
solo**, porque cada parser hereda de `genie.metaparser` (paquete `genie`) y usa `pyats.*`.
Esos paquetes solo publican wheels para Linux y macOS (verificado con la versión 26.10).

`pip install "netfish[genie]"` añade `netfish.genie_compat`, que instala
sustitutos mínimos y propios de esas dependencias (motor de esquemas compatible,
`MetaParser`, `oper_fill_tabular`). Si pyATS real está instalado, se usa ese.

```python
from netfish.genie_compat import genie_parse
genie_parse("iosxe", "show inventory", texto)
r1.parse("show inventory")     # usa Genie automáticamente si no hay parser nativo
```

```powershell
netfish parse --os iosxe -c "show interfaces" -f salida.txt --genie
```

Con los sustitutos importan unos 1 390 módulos de parsers (iosxe, ios, nxos, iosxr,
junos, asa, bigip y linux). Los pocos que fallan necesitan `netaddr` (incluido en el
extra) o partes de Genie SDK que no están en el modo de compatibilidad.

## CLI

```
netfish list | parse | exec | learn | diff | run        (alias corto: nf)
```

## Probar sin equipos

```powershell
netfish run examples\test_interfaces.py -t examples\lab\testbed_mock.yaml --html reporte.html
python examples\snapshot_diff_example.py
pytest examples\pytest_example --testbed examples\lab\testbed_mock.yaml
```

El laboratorio de ejemplo tiene `GigabitEthernet3` en up/down **a propósito**, para
que veas un fallo en el reporte.

## Añadir un parser

1. Crea `src/netfish/parsers/<os>/<comando>.py` con una subclase de `BaseParser`
   (regex) o de `TemplateParser` (TTP o TextFSM), y declara `os`, `commands` y `schema`.
2. Añade `tests/fixtures/<os>/<comando>/<caso>/input.txt` y `expected.json`.

## Publicar una versión

La publicación es automática. El workflow `.github/workflows/publish.yml` corre en cada
push a `main`, lee la versión de `pyproject.toml` y, si todavía no existe el tag
`v<versión>`, corre los tests en Windows y Linux, sube el paquete a PyPI con
*Trusted Publishing* (sin tokens) y crea el tag y la Release de GitHub con las notas del
`CHANGELOG.md` y el wheel/sdist adjuntos.

Para sacar una versión nueva:

1. Sube `version` en `pyproject.toml` y `__version__` en `src/netfish/__init__.py`
   (deben coincidir; el workflow lo comprueba).
2. Añade la sección `## [x.y.z] - fecha` al `CHANGELOG.md`.
3. Haz merge a `main`.

Si la versión no cambia, el workflow termina sin hacer nada. También se puede lanzar a
mano desde *Actions → Release → Run workflow*.

Configuración (una sola vez): en PyPI, *Publishing → trusted publisher* con owner
`jpesqueda`, repo `netfish`, workflow `publish.yml` y environment `pypi`.

## Desarrollo

```powershell
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest; ruff check src tests; mypy src
python -m build
```
