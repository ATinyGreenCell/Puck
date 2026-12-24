"""Puck server: the voice backend for Puck OS (speaks the XiaoZhi device protocol)."""

import os

# onnxruntime, which runs Puck's own small models, tells Microsoft what computer it runs on, and can tell which models it
# loads, unless this is set before it is loaded (its Privacy.md: from 1.32 on, on Linux and a Mac too). It is set here
# because all of Puck comes past here first, and what Puck starts takes it along. (README: "What leaves it")
os.environ["ORT_DISABLE_TELEMETRY"] = "1"


def main() -> None:
    from .app import main as run

    run()
