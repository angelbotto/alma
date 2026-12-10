#!/usr/bin/env python3
"""How much MCP servers add to a cold start: time to the first text of a trivial question, with every MCP the CLI
would load versus none, and then one server at a time.

  python3 scripts/medir_arranque.py claude [--veces 2]
  python3 scripts/medir_arranque.py codex  [--veces 2]
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

PREGUNTA = "Responde solo: ok"


def claude(args, cwd):
    argv = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--model", "sonnet", "--tools", ""] + args
    t0 = time.time()
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=cwd)
    p.stdin.write(PREGUNTA)
    p.stdin.close()
    for linea in p.stdout:
        e = json.loads(linea)
        if e.get("type") == "stream_event" and (e["event"].get("delta") or {}).get("type") == "text_delta":
            p.kill()
            return time.time() - t0
    return float("nan")


def codex(args, cwd):
    argv = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", cwd, "--json", "-c", 'model_reasoning_effort="low"'] + args + [PREGUNTA]
    t0 = time.time()
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for linea in p.stdout:
        if '"agent_message"' in linea or "agentMessage" in linea:
            p.kill()
            return time.time() - t0
    return float("nan")


def medir(fn, args, veces, cwd):
    return statistics.median(fn(args, cwd) for _ in range(veces))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("motor", choices=["claude", "codex"])
    a.add_argument("--veces", type=int, default=2)
    a = a.parse_args()
    with tempfile.TemporaryDirectory() as cwd:
        if a.motor == "claude":
            servidores = json.loads((Path.home() / ".claude.json").read_text()).get("mcpServers") or {}
            filas = [("todos (sin --strict-mcp-config)", []), ("ninguno (--strict-mcp-config)", ["--strict-mcp-config"])]
            for nombre, d in servidores.items():
                f = Path(cwd) / f"{nombre}.json"
                f.write_text(json.dumps({"mcpServers": {nombre: d}}))
                filas.append((f"solo {nombre}", ["--strict-mcp-config", "--mcp-config", str(f)]))
            fn = claude
        else:
            with open(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml", "rb") as f:
                servidores = list((tomllib.load(f).get("mcp_servers") or {}).keys())
            apagar = [x for s in servidores for x in ("-c", f"mcp_servers.{s}.enabled=false")]
            filas = [("todos los de config.toml", []), ("ninguno", apagar)]
            for s in servidores:
                filas.append((f"solo {s}", [x for o in servidores if o != s for x in ("-c", f"mcp_servers.{o}.enabled=false")]))
            fn = codex
        base = None
        for etiqueta, args in filas:
            t = medir(fn, args, a.veces, cwd)
            base = t if base is None and "ninguno" in etiqueta else base
            print(f"{etiqueta:<40} {t:5.2f} s al primer texto", flush=True)


if __name__ == "__main__":
    sys.exit(main())
