from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

PY = Path(__file__).resolve().parent
if str(PY) not in sys.path:
    sys.path.insert(0, str(PY))
import drs_runtime


def test_terminate_exact_ignores_reused_pid_without_killing_new_process():
    entry = {"pid": 12345, "create_time": 10.0, "cmdline": []}
    with patch("psutil.Process") as process, \
         patch.object(drs_runtime, "_process_matches", return_value=False), \
         patch.object(drs_runtime, "_pid_alive", return_value=True), \
         patch.object(drs_runtime, "_listeners", return_value={}), \
         patch.object(drs_runtime.subprocess, "run") as taskkill:
        process.return_value.create_time.return_value = 20.0
        drs_runtime._terminate_exact([entry], "breeze", ())
    taskkill.assert_not_called()



def test_managed_child_reuses_parent_runtime_without_starting_another_session():
    with patch.dict(os.environ, {"DRS_RUNTIME_MANAGED": "1"}, clear=False), \
         patch.object(drs_runtime, "preflight", side_effect=AssertionError("unexpected preflight")), \
         patch.object(drs_runtime, "acquire_session", side_effect=AssertionError("unexpected acquire")), \
         patch.object(drs_runtime, "switch_for_stage", side_effect=AssertionError("unexpected switch")):
        with drs_runtime.model_session("llm"):
            pass


def test_standalone_session_releases_owned_session_even_on_error():
    calls = []
    with patch.dict(os.environ, {}, clear=True), \
         patch.object(drs_runtime, "preflight", return_value={}) as preflight, \
         patch.object(drs_runtime, "acquire_session", side_effect=lambda: calls.append("acquire")), \
         patch.object(drs_runtime, "switch_for_stage", side_effect=lambda stage, kind: calls.append((stage, kind))), \
         patch.object(drs_runtime, "release_session", side_effect=lambda: calls.append("release")):
        try:
            with drs_runtime.model_session("llm"):
                raise ValueError("probe")
        except ValueError as exc:
            assert str(exc) == "probe"
        else:
            raise AssertionError("exception should propagate")
    preflight.assert_called_once_with()
    assert calls == ["acquire", ("standalone-utility", "llm"), "release"]


def test_terminate_exact_does_not_fail_when_an_unowned_process_holds_the_port():
    # Regression: a standalone Higgs launcher (its own PIDs, not ours) held :8090
    # after our recorded PIDs were already gone. That is not a failed shutdown.
    entry = {"pid": 12345, "create_time": 10.0, "cmdline": []}
    foreign = {8090: [{"pid": 999999, "port": 8090, "name": "audiocpp_server.exe",
                       "cmdline": [], "create_time": 20.0}]}
    with patch.object(drs_runtime, "_process_matches", return_value=True), \
         patch.object(drs_runtime, "_pid_alive", return_value=True), \
         patch.object(drs_runtime, "_listeners", return_value=foreign), \
         patch.object(drs_runtime.time, "sleep") as slept, \
         patch.object(drs_runtime.subprocess, "run") as taskkill:
        drs_runtime._terminate_exact([entry], "breeze", (8090,))
    taskkill.assert_called_once()
    slept.assert_not_called()


def test_terminate_exact_still_fails_when_an_owned_listener_survives():
    entry = {"pid": 12345, "create_time": 10.0, "cmdline": []}
    surviving = {8090: [{"pid": 12345, "port": 8090, "name": "audiocpp_server.exe",
                         "cmdline": [], "create_time": 10.0}]}
    with patch.object(drs_runtime, "_process_matches", return_value=True), \
         patch.object(drs_runtime, "_pid_alive", return_value=True), \
         patch.object(drs_runtime, "_listeners", return_value=surviving), \
         patch.object(drs_runtime.time, "monotonic", side_effect=[0.0, 1000.0]), \
         patch.object(drs_runtime.subprocess, "run"):
        try:
            drs_runtime._terminate_exact([entry], "breeze", (8090,))
        except RuntimeError as exc:
            assert "shutdown incomplete" in str(exc)
        else:
            raise AssertionError("an owned surviving listener must fail closed")
