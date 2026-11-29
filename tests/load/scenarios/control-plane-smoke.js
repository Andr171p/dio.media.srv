/**
 * Local Control Plane smoke scenario (one phase per run).
 *
 * Env:
 *   SCENARIO=prepare|sign_parts|batch_get|complete
 *   BASE_URL, TOKEN, NAMESPACE, UPLOAD_ID, ASSET_IDS, BATCH_SIZE, RATE, DURATION
 */
import { check } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import {
  ASSET_IDS,
  BATCH_SIZE,
  DURATION,
  RATE,
  UPLOAD_ID,
} from "../lib/config.js";
import {
  batchGetAssets,
  completeUpload,
  prepareUpload,
  signParts,
} from "../lib/media.js";

const SCENARIO = __ENV.SCENARIO || "prepare";
const preAllocatedVUs = Math.max(10, RATE * 2);
const maxVUs = Math.max(50, RATE * 5);

const execByScenario = {
  prepare: "prepareScenario",
  sign_parts: "signScenario",
  batch_get: "batchScenario",
  complete: "completeScenario",
};

if (!(SCENARIO in execByScenario)) {
  throw new Error(`Unknown SCENARIO=${SCENARIO}`);
}

export const options = {
  scenarios: {
    [SCENARIO]: {
      executor: "constant-arrival-rate",
      rate: SCENARIO === "complete" ? Math.max(1, Math.floor(RATE / 2)) : RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs,
      maxVUs,
      exec: execByScenario[SCENARIO],
      tags: { scenario: SCENARIO },
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
    checks: ["rate>0.95"],
    dropped_iterations: ["count<20"],
    http_req_duration: ["p(95)<500"],
  },
};

export function prepareScenario() {
  const uploadId = uuidv4();
  const response = prepareUpload(uploadId, {
    filename: `smoke-${uploadId}.bin`,
    sizeBytes: 2048,
    contentType: "application/octet-stream",
  });
  check(response, {
    "prepare created/idempotent": (r) => r.status === 201 || r.status === 200,
  });
}

export function signScenario() {
  if (!UPLOAD_ID) {
    throw new Error("UPLOAD_ID is required for sign scenario");
  }
  const partNumbers = Array.from({ length: BATCH_SIZE }, (_, index) => index + 1);
  signParts(UPLOAD_ID, partNumbers);
}

export function batchScenario() {
  if (ASSET_IDS.length === 0) {
    throw new Error("ASSET_IDS is required for batch scenario");
  }
  const response = batchGetAssets(ASSET_IDS);
  check(response, {
    "batch status is 200": (r) => r.status === 200,
  });
}

export function completeScenario() {
  const uploadId = uuidv4();
  const prepared = prepareUpload(uploadId, {
    filename: `complete-${uploadId}.bin`,
    sizeBytes: 1024,
    contentType: "application/octet-stream",
  });
  check(prepared, {
    "complete:prepare ok": (r) => r.status === 201 || r.status === 200,
  });

  const completed = completeUpload(uploadId, []);
  check(completed, {
    "complete status is 200": (r) => r.status === 200,
    "complete is finalizing": (r) => r.status === 200 && r.json("status") === "finalizing",
  });
}
