"""Command line interface: ``uv run policy-pilot --help``."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path

import typer

from policy_pilot.config import PROJECT_ROOT, get_settings

app = typer.Typer(
    add_completion=False,
    help="PolicyPilot: cited answers on Reg E / Reg Z dispute rules, for any date.",
)


def _log(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpx2", "openai", "lightrag", "nano-vectordb"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def ingest(
    rebuild: bool = typer.Option(True, help="Rebuild the version store from the pristine corpus."),
    graph: bool = typer.Option(True, help="Also build/resume the LightRAG index (OpenAI calls)."),
    verbose: bool = typer.Option(True),
) -> None:
    """Parse all 5 sources, extract + check metadata, build the store and the graph index."""
    _log(verbose)
    from policy_pilot.ingest.corpus import build_store
    from policy_pilot.store import Store

    store = build_store(fresh=True) if rebuild else Store()
    n = store.conn.execute("SELECT count(*) FROM versions").fetchone()[0]
    checks = store.conn.execute("SELECT count(*) FROM registry_checks").fetchone()[0]
    typer.echo(f"store: {n} document versions, {checks} registry discrepancies recorded")
    if graph:
        from policy_pilot.index import build_index

        inserted = asyncio.run(build_index(store))
        typer.echo(f"LightRAG: {inserted} versions inserted")


@app.command()
def index(verbose: bool = typer.Option(True)) -> None:
    """Build or resume the LightRAG index for versions not yet indexed."""
    _log(verbose)
    from policy_pilot.index import build_index
    from policy_pilot.store import Store

    typer.echo(f"LightRAG: {asyncio.run(build_index(Store()))} versions inserted")


@app.command()
def ask(
    question: str,
    as_of: str = typer.Option(None, "--as-of", help="YYYY-MM-DD (default: today)"),
    as_json: bool = typer.Option(False, "--json", help="Print the prediction JSON."),
    trace: bool = typer.Option(False, help="Show the tool calls."),
    graph: bool = typer.Option(None, help="Use LightRAG (default from USE_LIGHTRAG)."),
) -> None:
    """Ask one question."""
    _log(False)
    from policy_pilot.agent import PolicyPilot

    async def run():
        pilot = PolicyPilot(use_graph=graph)
        try:
            return await pilot.ask(question, date.fromisoformat(as_of) if as_of else None)
        finally:
            await pilot.close()

    res = asyncio.run(run())
    if as_json:
        typer.echo(json.dumps(res.prediction(), indent=2, ensure_ascii=False))
        return
    typer.echo(f"\nAs of {res.as_of}{'  [REFUSED]' if res.refused else ''}\n")
    typer.echo(res.answer + "\n")
    for c in res.citations:
        typer.echo(f'  [{c["doc_id"]} v{c["version"]}] "{c["quote"]}"')
    if res.reg_refs:
        typer.echo("  Regulation: " + ", ".join(res.reg_refs))
    if trace:
        typer.echo("\nTools: " + ", ".join(t["tool"] for t in res.trace))
    typer.echo(f"\n({res.seconds}s, {res.usage.get('input_tokens', 0):,} input tokens)")


@app.command("apply-changes")
def apply_changes(
    release: str = typer.Option("all", help="Release folder name prefix, or 'all'."),
    graph: bool = typer.Option(True, help="Update the LightRAG index too."),
    verbose: bool = typer.Option(True),
) -> None:
    """Apply change releases in order (idempotent)."""
    _log(verbose)
    from policy_pilot.changes import apply_release, list_releases
    from policy_pilot.index import GraphIndex
    from policy_pilot.store import Store

    async def run():
        store = Store()
        idx = GraphIndex() if graph else None
        try:
            for rel in list_releases():
                if release != "all" and not rel.name.startswith(release):
                    continue
                for r in await apply_release(store, rel, idx):
                    typer.echo(f"{rel.name} {r['event_id']}: {r['outcome']} {r.get('detail', '')}")
                if release != "all":
                    break
        finally:
            if idx:
                await idx.close()

    asyncio.run(run())


@app.command("changes-log")
def changes_log(out: Path = typer.Option(PROJECT_ROOT / "submission/changes_applied.md")) -> None:
    """Write the change-feed log (Markdown)."""
    from policy_pilot.changes import changes_markdown
    from policy_pilot.store import Store

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(changes_markdown(Store()), encoding="utf-8")
    typer.echo(f"wrote {out}")


@app.command("registry-report")
def registry_report(
    out: Path = typer.Option(PROJECT_ROOT / "submission/registry_checks.md"),
) -> None:
    """Write the document-vs-registry discrepancy report."""
    from policy_pilot.store import Store

    rows = (
        Store()
        .conn.execute(
            "SELECT field, path, registry_value, document_value, resolution FROM registry_checks "
            "ORDER BY field, path"
        )
        .fetchall()
    )
    lines = [
        "# Registry vs documents",
        "",
        "Every disagreement between `data/registry/dms_export.csv` and the documents "
        "themselves, and how it was resolved (the document wins).",
        "",
        "| Field | File | Registry | Document | Resolution |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['field']} | {r['path']} | {r['registry_value']} | "
            f"{r['document_value']} | {r['resolution']} |"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    typer.echo(f"wrote {out} ({len(rows)} rows)")


@app.command("eval")
def evaluate(
    run: str = typer.Option("latest", help="Run name (folder under var/eval)."),
    ids: str = typer.Option(None, help="Comma-separated question IDs (default: all)."),
    subset: str = typer.Option(None, help="'change' = only change-sensitive questions."),
    concurrency: int = typer.Option(6),
    graph: bool = typer.Option(None, help="Use LightRAG (default from USE_LIGHTRAG)."),
    verbose: bool = typer.Option(True),
) -> None:
    """Run the public questions and score them."""
    _log(verbose)
    from policy_pilot.agent import PolicyPilot
    from policy_pilot.evaluation import run_eval, summary_markdown

    async def go():
        pilot = PolicyPilot(use_graph=graph)
        try:
            return await run_eval(
                run,
                concurrency=concurrency,
                pilot=pilot,
                ids=ids.split(",") if ids else None,
                subset=subset,
            )
        finally:
            await pilot.close()

    summary = asyncio.run(go())
    typer.echo(summary_markdown(summary))


@app.command()
def report(
    runs: str = typer.Option(None, help="Comma-separated run names (default: all)."),
    out: Path = typer.Option(PROJECT_ROOT / "submission/eval_runs.md"),
) -> None:
    """Write the per-run tables and the per-question diff across runs."""
    from policy_pilot.evaluation import runs_report

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(runs_report(runs.split(",") if runs else None), encoding="utf-8")
    typer.echo(f"wrote {out}")


@app.command()
def status() -> None:
    """Show what is built and applied."""
    from policy_pilot.store import Store

    s = get_settings()
    if not s.store_path.exists():
        typer.echo("store not built: run `policy-pilot ingest`")
        raise typer.Exit(1)
    st = Store()
    n = st.conn.execute("SELECT count(*) FROM versions").fetchone()[0]
    typer.echo(f"versions: {n}")
    typer.echo(f"releases applied: {st.get_kv('releases_applied', '[]')}")
    status_file = s.lightrag_dir / "kv_store_doc_status.json"
    if status_file.exists():
        data = json.loads(status_file.read_text())
        done = sum(1 for v in data.values() if v.get("status") == "processed")
        typer.echo(f"LightRAG documents processed: {done}")
    else:
        typer.echo("LightRAG index: not built")


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8000) -> None:
    """Start the HTTP API and web UI."""
    import uvicorn

    uvicorn.run("policy_pilot.api:app", host=host, port=port)


def main() -> None:
    app()
