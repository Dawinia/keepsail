"""Shared helpers for the daemon integration tests.

Post-demotion (design 2026-07-03) the resident process is a pure observer host —
no UDS socket, no gate dispatch — so the socket-liveness / daemon-killer helpers
and the hook-query-timeout fixture that the retired UDS server needed are gone.
Lifecycle fixtures are seeded through `tests.change_logs.seed`.
"""
