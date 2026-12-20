"""Puck server: the voice backend for Puck OS (speaks the XiaoZhi device protocol)."""


def main() -> None:
    from .app import main as run

    run()
