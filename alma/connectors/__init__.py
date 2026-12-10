"""Connectors: how alma reaches an outside account (Google today; GitHub, Linear, Slack follow the same mold).

A connector is a module in this folder exposing:

  NOMBRE                              "google"
  agregar(id, servicios, solo_leer, remoto) -> int    connect an account; long-lived secrets go to the vault only
  quitar(id) -> bool                  forget it
  probar(id) -> str                   "vigente", or raise Reconectar
  cuentas() -> [{"id", "servicios"}]  what the vault holds
  plan(permiso, concedidos) -> dict   what a pass for one agent permission would hold (pure, unit-tested)
  pase(id, permiso, fuera) -> dict    mint a short-lived credential for one agent; must include "expira" (epoch).
                                      `fuera` lists solo-claude topics on a non-Claude engine: hide what matches them

and optionally:
  DEFECTO                             services granted when `alma <agent> can` names none
  RULES                               {rule: {"herramientas": [regex], "texto": [regex]}}: how its CLI's actions
                                      look, so rules like enviar-correo or borrar catch them
  servicios_validos(lista)            validate service names
  migrar(env)                         import accounts from an existing install

and, if it ships a CLI wrapper for agents, a script in bin/pase/ that reads the pass from $ALMA_PASES.
Connectors are plugins: a module in this folder or in $ALMA_HOME/_comun/plugins/connectors/. See README.md here."""
from .. import plugins


def nombres() -> list:
    return list(plugins.listar("connectors"))


def conector(nombre: str):
    return plugins.modulo("connectors", nombre)


def todos() -> list:
    return [conector(n) for n in nombres()]


def por_defecto() -> str:
    """The connector an account id without a prefix belongs to: `accounts.default_connector`, or the only one."""
    from ..config import global_conf

    elegido = (global_conf().get("cuentas") or {}).get("default_connector") if isinstance(global_conf().get("cuentas"), dict) else None
    n = nombres()
    return elegido or (n[0] if len(n) == 1 else "google" if "google" in n else (n[0] if n else ""))
