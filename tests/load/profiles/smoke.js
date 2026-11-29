/**
 * Smoke profile defaults for local Control Plane checks.
 * Prefer: uv run python tests/load/harness/run_smoke.py --start-api
 * Auth is overridden in tests/load/harness/app.py (not in service code).
 */
export const options = {
  scenarios: {
    smoke: {
      executor: "constant-arrival-rate",
      rate: 10,
      timeUnit: "1s",
      duration: "2m",
      preAllocatedVUs: 20,
      maxVUs: 50,
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
    dropped_iterations: ["count<20"],
    http_req_duration: ["p(95)<500"],
  },
};
