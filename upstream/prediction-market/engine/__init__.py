"""engine/ — pure-Python trading engine core for the V4.2 paper-trading terminal.

This package must NEVER import Flask (or any web-framework module). It is
thread-safe, stdlib + requests only, and runs headless via ``python -m engine.cli``.
"""
