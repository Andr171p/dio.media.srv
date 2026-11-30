/**
 * Media Core load: prepare → S3 PUT → complete → poll until READY (Time to Ready).
 *
 * Requires full stack: API + outbox relay + Temporal workers.
 *
 * Env: BASE_URL, TOKEN, NAMESPACE, RATE, DURATION, FILE_SIZE_BYTES, READY_TIMEOUT_MS
 */
import { check, sleep } from "k6";
import { Trend } from "k6/metrics";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import { DURATION, RATE } from "../lib/config.js";
import {
  completeUpload,
  getAsset,
  prepareUpload,
  putPresigned,
} from "../lib/media.js";

const FILE_SIZE_BYTES = Number(__ENV.FILE_SIZE_BYTES || 2048);
const READY_TIMEOUT_MS = Number(__ENV.READY_TIMEOUT_MS || 120000);
const POLL_INTERVAL_S = Number(__ENV.POLL_INTERVAL_S || 0.4);
const ITERATIONS = Number(__ENV.ITERATIONS || 9);
const VUS = Number(__ENV.VUS || 3);
// Prefer shared-iterations for smoke (pipeline is slow). Set EXECUTOR=arrival for saturation.
const EXECUTOR = __ENV.EXECUTOR || "shared";

const timeToReady = new Trend("time_to_ready_ms", true);

const payload = "x".repeat(FILE_SIZE_BYTES);
const rate = Math.max(1, RATE);
const preAllocatedVUs = Math.max(5, rate * 3);
const maxVUs = Math.max(20, rate * 8);

const scenario =
  EXECUTOR === "arrival"
    ? {
        executor: "constant-arrival-rate",
        rate,
        timeUnit: "1s",
        duration: DURATION,
        preAllocatedVUs,
        maxVUs,
        exec: "ingestionReadyScenario",
        tags: { scenario: "ingestion_ready" },
      }
    : {
        executor: "shared-iterations",
        vus: VUS,
        iterations: ITERATIONS,
        maxDuration: DURATION === "2m" ? "5m" : DURATION,
        exec: "ingestionReadyScenario",
        tags: { scenario: "ingestion_ready" },
      };

export const options = {
  scenarios: {
    ingestion_ready: scenario,
  },
  thresholds: {
    checks: ["rate>0.90"],
    http_req_failed: ["rate<0.10"],
    // Full path (outbox → Temporal → scan) is slower than control-plane API.
    time_to_ready_ms: ["p(95)<120000"],
  },
};

export function ingestionReadyScenario() {
  const uploadId = uuidv4();
  const started = Date.now();

  const prepare = prepareUpload(uploadId, {
    filename: `load-${uploadId}.bin`,
    sizeBytes: FILE_SIZE_BYTES,
    contentType: "application/octet-stream",
  });
  const prepareOk = check(prepare, {
    "prepare created": (r) => r.status === 201 || r.status === 200,
  });
  if (!prepareOk) {
    return;
  }

  const body = prepare.json();
  const grant = body.grant;
  const assetId = body.upload.assetId;
  if (!grant || !grant.url) {
    check(null, { "grant present": () => false });
    return;
  }

  const put = putPresigned(
    grant.url,
    payload,
    (grant.headers && grant.headers["Content-Type"]) || "application/octet-stream",
  );
  const putOk = check(put, {
    "presigned put ok": (r) => r.status === 200 || r.status === 204,
  });
  if (!putOk) {
    return;
  }

  const complete = completeUpload(uploadId, []);
  const completeOk = check(complete, {
    "complete ok": (r) => r.status === 200,
  });
  if (!completeOk) {
    return;
  }

  const deadline = Date.now() + READY_TIMEOUT_MS;
  let ready = false;
  while (Date.now() < deadline) {
    const asset = getAsset(assetId);
    if (asset.status === 200) {
      const status = asset.json().status;
      if (status === "ready") {
        ready = true;
        break;
      }
      if (status === "rejected" || status === "deleted" || status === "deleting") {
        check(null, { "asset reached READY": () => false });
        return;
      }
    }
    sleep(POLL_INTERVAL_S);
  }

  check(null, { "asset reached READY": () => ready });
  if (ready) {
    timeToReady.add(Date.now() - started);
  }
}
