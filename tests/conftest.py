"""Test-session setup.

pytest evaluates ``skipif`` conditions while it imports each test module, and it does that
before any test module gets to import ``langgraph_agent_lab.llm`` -- the module whose import
side effect loads ``.env``. Without this file the API-key guard in test_graph_smoke.py reads
an empty environment and silently skips six real end-to-end tests even when a key is present.

conftest.py is imported before test collection, so loading the env here fixes the ordering.
"""

from langgraph_agent_lab.llm import load_env

load_env()
