# Netfish

Framework de automatización y pruebas de red **tipo pyATS/Genie, 100 % nativo en
Windows 10/11**: sin WSL, Docker ni Cygwin, y sin `fcntl`, `pty` ni `termios`.
Es un diseño propio, inspirado en pyATS, que no copia su código.

| Pieza de pyATS/Genie            | En netfish                                                         |
|---------------------------------|--------------------------------------------------------------------|
| `testbed.yaml` + `%ENV{}`       | `load_testbed()` con `%ENV{}`, `%KEYRING{}` y `%ASK{}`             |
| Unicon (connect/execute/config) | `Device.connect/execute/configure` con Netmiko, Scrapli o mock     |
| `device.parse()`                | Parsers nativos Pydantic, o los de Genie como respaldo             |
| `device.learn()` (Genie Ops)    | `device.learn("interface" \| "platform" \| "pool")`                |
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
netfish learn -t testbed.yaml -f interface platform -c "show running-config" -o snap_antes
# ... ventana de cambio ...
netfish learn -t testbed.yaml -f interface platform -c "show running-config" -o snap_despues
netfish diff snap_antes snap_despues --json cambios.json     # código de salida 1 si hay cambios
```

```
=== R1 / interface: 2 cambio(s)
  ~ Loopback0.enabled: True -> False
  ~ Loopback0.oper_status: 'up' -> 'down'
=== R1 / platform: sin cambios          (uptime se excluye por defecto)
```

Features incluidos: `interface` (iosxe/ios/eos), `platform` (iosxe/ios/eos) y `pool` (F5).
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

## Publicar en PyPI

El nombre `netfish` está libre en PyPI, pero **PyPI no reserva nombres**: el primero
que suba un paquete con ese nombre se lo queda. Los pasos, una sola vez:

1. Crea una cuenta en <https://pypi.org/account/register/> y activa 2FA (obligatorio).
2. Sube el código a GitHub (por ejemplo `jpesqueda/netfish`).
3. En PyPI ve a *Your projects → Publishing → Add a new pending publisher* y rellena:
   owner `jpesqueda`, repositorio `netfish`, workflow `publish.yml`, environment `pypi`.
   Esto crea el proyecto en PyPI la primera vez que publiques, sin tokens.
4. En GitHub, *Settings → Environments*, crea el environment `pypi`.
5. Publica una *Release* en GitHub (tag `v0.1.0`): el workflow
   `.github/workflows/publish.yml` construye el wheel/sdist y los sube con
   *Trusted Publishing*.

Para ensayar antes, repite el paso 3 en <https://test.pypi.org> y lanza el workflow a
mano (*Actions → Publish → Run workflow*, destino `testpypi`).

## Desarrollo

```powershell
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest; ruff check src tests; mypy src
python -m build
```
