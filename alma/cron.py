"""Five-field cron (minute hour day month weekday), local time. Numbers, `*`, lists, ranges and steps;
weekday 0–7 (0 and 7 are Sunday). Day and weekday follow cron: when both are restricted, either one matches."""
from datetime import datetime, timedelta

LIMITES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _campo(txt: str, lo: int, hi: int) -> set:
    out = set()
    for parte in txt.split(","):
        rango, _, paso = parte.partition("/")
        paso = int(paso) if paso else 1
        if rango == "*":
            a, b = lo, hi
        elif "-" in rango:
            a, b = (int(x) for x in rango.split("-", 1))
        else:
            a = b = int(rango)
            if paso > 1:
                b = hi
        if not (lo <= a <= hi and lo <= b <= hi) or a > b or paso < 1:
            raise ValueError(f"cron: «{parte}» fuera de {lo}-{hi}")
        out.update(range(a, b + 1, paso))
    return out


class Cron:
    def __init__(self, expr: str):
        partes = expr.split()
        if len(partes) != 5:
            raise ValueError(f"cron: «{expr}» necesita 5 campos (minuto hora día mes día-de-semana)")
        self.expr = expr
        self.min, self.hora, self.dia, self.mes, dow = (_campo(p, *l) for p, l in zip(partes, LIMITES))
        self.dow = {d % 7 for d in dow}
        self.todo_dia, self.todo_dow = partes[2] == "*", partes[4] == "*"

    def coincide(self, t: datetime) -> bool:
        if t.minute not in self.min or t.hour not in self.hora or t.month not in self.mes:
            return False
        dia, dow = t.day in self.dia, (t.weekday() + 1) % 7 in self.dow
        if self.todo_dia or self.todo_dow:
            return dia and dow
        return dia or dow

    def anterior(self, t: datetime, horas: int = 48):
        """The latest matching minute at or before t (within `horas`), or None."""
        t = t.replace(second=0, microsecond=0)
        for _ in range(horas * 60 + 1):
            if self.coincide(t):
                return t
            t -= timedelta(minutes=1)
        return None

    def siguiente(self, t: datetime, dias: int = 366):
        t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(dias * 1440):
            if self.coincide(t):
                return t
            t += timedelta(minutes=1)
        return None
