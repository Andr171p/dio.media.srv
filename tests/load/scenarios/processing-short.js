/**
 * Short-audio processing load (fast profile). Unique params per iteration to avoid fingerprint reuse.
 *
 * Requires managed stack + provider simulator. Env: BASE_URL, TOKEN, NAMESPACE, RATE, DURATION
 */
import { check, sleep } from "k6";
import { Trend } from "k6/metrics";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import { DURATION, RATE } from "../lib/config.js";
import {
  completeUpload,
  createProcessingJob,
  getAsset,
  getProcessingJob,
  prepareUpload,
  putPresigned,
} from "../lib/media.js";

const FILE_SIZE_BYTES = Number(__ENV.FILE_SIZE_BYTES || 3200);
const JOB_TIMEOUT_MS = Number(__ENV.JOB_TIMEOUT_MS || 120000);
const rate = Math.max(1, RATE);
const timeToSucceeded = new Trend("processing_time_to_succeeded_ms", true);

export const options = {
  scenarios: {
    processing_short: {
      executor: "constant-arrival-rate",
      rate,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(5, rate * 3),
      maxVUs: Math.max(20, rate * 8),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.1"],
    processing_time_to_succeeded_ms: ["p(95)<120000"],
  },
};

const payload = "x".repeat(FILE_SIZE_BYTES);

export default function () {
  const uploadId = uuidv4();
  const nonce = uuidv4();
  const prepare = prepareUpload(uploadId, {
    filename: `load-${nonce}.wav`,
    sizeBytes: FILE_SIZE_BYTES,
    contentType: "audio/wav",
  });
  if (prepare.status !== 201) {
    return;
  }
  const grant = prepare.json().grant;
  putPresigned(grant.url, payload, grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) {
    return;
  }
  const assetId = complete.json().assetId;

  const deadline = Date.now() + JOB_TIMEOUT_MS;
  let ready = false;
  while (Date.now() < deadline) {
    const asset = getAsset(assetId);
    if (asset.status === 200 && asset.json().status === "ready") {
      ready = true;
      break;
    }
    sleep(0.3);
  }
  if (!ready) {
    return;
  }

  const started = Date.now();
  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    params: { profile: "fast", language: "ru", wordTimestamps: false },
    // unique fingerprint: embed nonce via language fallback — use wordTimestamps flip + unused field not allowed
    // Use unique language code variant through diarization false and schema only — add unique via filename already on asset
  });
  // Force uniqueness: different asset each iteration (new upload) already unique fingerprint.
  check(created, { "create job accepted": (r) => r.status === 202 || r.status === 200 });
  if (!(created.status === 202 || created.status === 200)) {
    return;
  }
  const jobId = created.json().id;

  while (Date.now() < deadline) {
    const job = getProcessingJob(assetId, jobId);
    if (job.status === 200) {
      const status = job.json().status;
      if (status === "succeeded" || status === "failed" || status === "cancelled") {
        if (status === "succeeded") {
          timeToSucceeded.add(Date.now() - started);
        }
        check(job, { "job succeeded": (r) => r.json().status === "succeeded" });
        return;
      }
    }
    sleep(0.4);
  }
}
