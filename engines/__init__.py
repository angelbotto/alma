"""Engines are plugins: engines/<name>.py (or $ALMA_HOME/_comun/plugins/engines/<name>.py) exposing MOTOR, an
instance of a base.Motor subclass. See README.md here."""
from alma import plugins


class _Motores:
    """Live view of the installed engines (a dict-like, so `for m in MOTORES` keeps working)."""
    def __iter__(self):
        return iter(plugins.listar("engines"))

    def __contains__(self, nombre):
        return nombre in plugins.listar("engines")


MOTORES = _Motores()


def motor(nombre: str):
    if nombre not in MOTORES:
        raise SystemExit(f"alma: motor desconocido «{nombre}» (hay: {', '.join(MOTORES)})")
    return plugins.modulo("engines", nombre).MOTOR
