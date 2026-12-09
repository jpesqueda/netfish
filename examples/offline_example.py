"""Ejemplo sin conexión: parsear un archivo de texto guardado."""

import json
from pathlib import Path

from netfish import parse

raw = Path(__file__).with_name("sample_show_ip_int_brief.txt").read_text(encoding="utf-8")
print(json.dumps(parse(os="iosxe", command="show ip interface brief", raw_output=raw), indent=2))
