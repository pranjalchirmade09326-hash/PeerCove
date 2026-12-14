"""
Sandboxed Python Runner for PeerCove Data Science (DS) Pillar.

Executes quantitative wellbeing calculations (rolling 7d vs 28d mood baselines,
z-scores, trend velocity) in an isolated Python subprocess so agents never
guess or hallucinate statistics in LLM text.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional

_SANDBOX_TIMEOUT_SECONDS = 3.0

_WELLBEING_METRICS_SCRIPT = """
import json
import math
import statistics
import sys

payload = json.loads(sys.stdin.read() or "{}")
scores = [float(x) for x in payload.get("scores", []) if x is not None]

if not scores:
    print(json.dumps({
        "count": 0,
        "mood_avg_7d": None,
        "mood_avg_28d": None,
        "mood_z_score": None,
        "wellbeing_trend": "insufficient_data",
        "acute_stress_flag": False,
    }))
    sys.exit(0)

recent_7 = scores[-7:]
baseline_28 = scores[-28:]

avg_7 = round(statistics.fmean(recent_7), 2)
avg_28 = round(statistics.fmean(baseline_28), 2)

z_score = 0.0
if len(baseline_28) >= 2:
    stdev = statistics.pstdev(baseline_28)
    if stdev > 1e-6:
        z_score = round((recent_7[-1] - avg_28) / stdev, 2)

trend = "stable"
if len(scores) < 3:
    trend = "insufficient_data"
elif avg_7 - avg_28 >= 0.6 or z_score >= 0.75:
    trend = "improving"
elif avg_7 - avg_28 <= -0.6 or z_score <= -0.75:
    trend = "declining"

acute_stress = bool(recent_7[-1] <= 3.0 or z_score <= -1.5)

print(json.dumps({
    "count": len(scores),
    "latest_mood": scores[-1],
    "mood_avg_7d": avg_7,
    "mood_avg_28d": avg_28,
    "mood_z_score": z_score,
    "wellbeing_trend": trend,
    "acute_stress_flag": acute_stress,
}))
"""


def run_sandboxed_python(
    script: str,
    input_payload: Optional[Dict[str, Any]] = None,
    timeout_seconds: float = _SANDBOX_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """
    Runs a Python DS script in an isolated subprocess with minimal environment
    and strict timeout, returning parsed JSON stdout.
    """
    safe_env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PYTHONIOENCODING": "utf-8",
    }
    proc = subprocess.run(
        [sys.executable, "-I", "-c", script],
        input=json.dumps(input_payload or {}),
        text=True,
        capture_output=True,
        timeout=timeout_seconds,
        env=safe_env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"DS sandbox error: {proc.stderr.strip()}")
    stdout = proc.stdout.strip()
    return json.loads(stdout) if stdout else {}


def compute_wellbeing_metrics(mood_history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Extracts numeric scale_value entries from mood history and computes
    7d/28d rolling baselines and z-scores inside the isolated Python runner.
    """
    scores: List[float] = []
    for entry in mood_history or []:
        if isinstance(entry, dict):
            val = entry.get("scale_value", entry.get("score", entry.get("mood")))
            if isinstance(val, (int, float)):
                scores.append(float(val))
        elif isinstance(entry, (int, float)):
            scores.append(float(entry))

    if not scores:
        return {
            "count": 0,
            "mood_avg_7d": None,
            "mood_avg_28d": None,
            "mood_z_score": None,
            "wellbeing_trend": "insufficient_data",
            "acute_stress_flag": False,
        }

    return run_sandboxed_python(_WELLBEING_METRICS_SCRIPT, {"scores": scores})
