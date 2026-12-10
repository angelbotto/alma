## Linear (`lin`)

`lin` lee y escribe en Linear; el equipo decide el workspace (no eliges llave). Úsalo en solo lectura salvo que la
persona apruebe un cambio:

- `lin mine --json` — lo asignado a la persona.
- `lin list-issues --team <EQUIPO> [--state "In Progress"] [--query "…"] --json` — issues de un equipo.
- `lin issue <ID> --json` · `lin board <EQUIPO>` · `lin project list --team <EQUIPO>` · `lin teams`.

Escribir (`lin create`, `lin status set`, `lin comment add`, `lin attach`, `lin link`, `lin project create`) cambia
Linear para todo el equipo: muéstralo y pide el GO con un PENDIENTE. Si una regla `solo-claude` cubre un equipo
(por ejemplo los de Acme), solo lo lees con el motor Claude.
