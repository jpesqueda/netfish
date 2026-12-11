"""Arista EOS: ``show vlan`` (mismo esquema que ``show vlan brief`` de IOS-XE).

Ejemplo de salida::

    VLAN  Name                             Status    Ports
    ----- -------------------------------- --------- -------------------------------
    1     default                          active    Et3, Et4, Et5
    10    USERS                            active    Cpu, Et1, Et2
    20    VOICE                            suspended
"""

from __future__ import annotations

from ..iosxe.show_vlan_brief import ShowVlanBrief as _IosxeShowVlanBrief


class ShowVlan(_IosxeShowVlanBrief):
    os = ("eos", "arista")
    commands = ("show vlan", "show vlan brief")
