"""Create or upgrade LangGraph's checkpoint tables. Run after `alembic upgrade head`."""

from app.engine.runner import checkpointer

if __name__ == "__main__":
    with checkpointer() as saver:
        saver.setup()
