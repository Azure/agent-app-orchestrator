"""The Container Apps worker must import without the hosted-only SDKs.

The ``container_apps`` image installs ``requirements-container-apps.txt`` and
intentionally omits ``agent-framework-foundry-hosting`` and
``azure-ai-agentserver``. The probe blocks those packages in a fresh
interpreter to reproduce that image. Import success is not proof of deployed
readiness.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"

HOSTED_ONLY_BLOCKER = """
import importlib.abc, sys

class _HostedOnlyBlocker(importlib.abc.MetaPathFinder):
    blocked = ("agent_framework_foundry_hosting", "azure.ai.agentserver")

    def find_spec(self, name, path=None, target=None):
        if any(name == root or name.startswith(root + ".") for root in self.blocked):
            raise ModuleNotFoundError(f"No module named '{name}'", name=name)
        return None

sys.meta_path.insert(0, _HostedOnlyBlocker())
"""


def _import_without_hosted_sdks(import_statement: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC_ROOT)
    env.pop("APP_CONFIG_ENDPOINT", None)
    env.pop("APPLICATIONINSIGHTS_CONNECTION_STRING", None)
    return subprocess.run(
        [sys.executable, "-c", HOSTED_ONLY_BLOCKER + import_statement],
        cwd=SRC_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_blocker_reproduces_the_container_apps_image() -> None:
    completed = _import_without_hosted_sdks("import agent_framework_foundry_hosting")
    assert completed.returncode != 0
    assert "ModuleNotFoundError" in completed.stderr


def test_container_apps_worker_imports_without_hosted_only_sdks() -> None:
    completed = _import_without_hosted_sdks("import native.durable")
    assert completed.returncode == 0, (
        "native.durable (the Container Apps worker) must not import hosted-only "
        f"SDKs at module level:\n{completed.stderr}"
    )


def test_knowledge_module_defers_hosted_only_sdks() -> None:
    completed = _import_without_hosted_sdks(
        "import native.knowledge as k\n"
        "assert k.KNOWLEDGE_TOOL\n"
    )
    assert completed.returncode == 0, completed.stderr
