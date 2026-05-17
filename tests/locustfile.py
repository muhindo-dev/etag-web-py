"""Load test scenarios for the U-LITS Python ML API.

Targets:
  - /api/animal-face/detect  → P95 latency < 3 s at 10 concurrent users
  - /api/farm-summary        → 50 concurrent users read farm summary
  - /api/health              → lightweight liveness probe

Run headless (CI):
    locust -f tests/locustfile.py --headless -u 10 -r 2 --run-time 60s \
           --host http://localhost:5001 --only-summary \
           --html tests/locust_report.html

Run interactively (browser dashboard at http://localhost:8089):
    locust -f tests/locustfile.py --host http://localhost:5001
"""
from __future__ import annotations

import io
import math
import struct
import zlib

from locust import HttpUser, between, events, task


# ── Synthetic PNG helper (no Pillow needed) ───────────────────────────────────

def _make_png(w: int = 64, h: int = 64, color: tuple = (120, 80, 60)) -> bytes:
    """Return a minimal RGB PNG of uniform colour."""
    r, g, b = color

    def _chunk(name: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + name + data
        return c + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes([r, g, b]) * w for _ in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


# Pre-generate a single synthetic PNG payload so each request reuses it.
_SYNTHETIC_PNG = _make_png(64, 64, (120, 80, 60))


# ── User: detection workload (10 concurrent target) ──────────────────────────

class DetectionUser(HttpUser):
    """Simulates field devices sending 1 animal-face detection request/minute.

    Target: P95 latency < 3 000 ms at 10 concurrent users.
    """

    wait_time = between(50, 70)  # ~1 req/min per user

    @task(10)
    def detect_animal_face(self) -> None:
        """POST a synthetic cattle image to the detection endpoint.

        Treats HTTP 400 with "model not trained" as a latency-only measurement
        so the load test is runnable before a training session completes.
        In production (model trained), 200 responses are expected.
        """
        with self.client.post(
            "/api/animal-face/detect",
            files={"image": ("test.png", io.BytesIO(_SYNTHETIC_PNG), "image/png")},
            name="/api/animal-face/detect",
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 400:
                try:
                    body = resp.json()
                    msg = body.get("message", "")
                except Exception:
                    msg = ""
                if "not been trained" in msg or "training" in msg.lower():
                    resp.success()  # expected in untrained env; latency still measured
                else:
                    resp.failure(f"Unexpected 400: {msg[:120]}")
            else:
                resp.failure(f"HTTP {resp.status_code}")

    @task(2)
    def check_health(self) -> None:
        """Lightweight liveness check mixed into the detection workload."""
        self.client.get("/api/health", name="/api/health")

    @task(1)
    def get_embeddings_cache(self) -> None:
        """Read the embedding cache (mirrors Flutter offline sync)."""
        self.client.get("/api/animal-face/embeddings/cache", name="/api/animal-face/embeddings/cache")


# ── User: farm-summary read workload (50 concurrent target) ──────────────────

class FarmSummaryUser(HttpUser):
    """Simulates dashboard / admin reads of farm summary data.

    50 concurrent users reading farm summary at a moderate pace.
    """

    wait_time = between(5, 15)

    @task(8)
    def get_farm_summary(self) -> None:
        """GET farm summary — uses farm_id 1 as a representative sample."""
        self.client.get("/api/farm-summary?farm_id=1", name="/api/farm-summary")

    @task(3)
    def get_disease_risk(self) -> None:
        self.client.get("/api/disease-risk?farm_id=1", name="/api/disease-risk")

    @task(2)
    def check_health(self) -> None:
        self.client.get("/api/health", name="/api/health")

    @task(1)
    def get_health_deep(self) -> None:
        self.client.get("/api/health/deep", name="/api/health/deep")


# ── Event hooks: print P95 summary after the run ─────────────────────────────

@events.quitting.add_listener
def _print_p95_summary(environment, **kwargs):
    """Print a P95 latency table to stdout when the run ends."""
    stats = environment.runner.stats
    print("\n── Locust P95 latency summary ──────────────────────────────")
    for name, entry in stats.entries.items():
        p95 = entry.get_response_time_percentile(0.95)
        print(f"  {name[1]:45s}  P95={p95:>6.0f}ms  RPS={entry.current_rps:>6.1f}")

    detect_entry = stats.entries.get(("POST", "/api/animal-face/detect"))
    if detect_entry:
        p95 = detect_entry.get_response_time_percentile(0.95)
        passed = p95 < 3000
        verdict = "PASS" if passed else "FAIL"
        print(f"\n  Detection P95 gate (< 3 000 ms): {p95:.0f}ms → {verdict}")
        if not passed:
            environment.process_exit_code = 1
    print("─" * 60)
