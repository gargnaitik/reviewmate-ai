"""Postgres checkpointer: makes every graph run durable.

After each step, LangGraph writes the full state to Postgres under the run's
thread_id. A paused (interrupted) review is just rows in the database, so it
survives API restarts, redeploys and free-tier sleep.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.graph.state import STATE_CLASSES


def make_serde() -> JsonPlusSerializer:
    """Only rebuild *our* classes from stored checkpoints. By default the serializer
    will import and instantiate any class named in the data, so a tampered DB row
    could run arbitrary code."""
    return JsonPlusSerializer(allowed_msgpack_modules=[(c.__module__, c.__name__) for c in STATE_CLASSES])


@asynccontextmanager
async def postgres_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    pool = AsyncConnectionPool(
        database_url,
        min_size=1,
        max_size=5,
        open=False,
        # Neon suspends idle compute and drops connections; check before handing one out.
        check=AsyncConnectionPool.check_connection,
        max_idle=240,
        # autocommit + dict rows are what AsyncPostgresSaver expects;
        # prepare_threshold=0 keeps it working behind PgBouncer-style poolers too.
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=30)
    try:
        saver = AsyncPostgresSaver(pool, serde=make_serde())
        await saver.setup()  # creates/migrates the checkpoint tables; safe to run every start
        yield saver
    finally:
        await pool.close()
