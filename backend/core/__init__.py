"""Framework-agnostic domain engine for the Factory Traffic & Bay Interlock System.

Pure Python only — no Django / DRF imports here, so the state machine,
scheduling and safety invariants can be tested without HTTP or a browser.
"""
