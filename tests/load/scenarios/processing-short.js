/**
 * Short-audio processing load (fast profile). Unique params per iteration to avoid fingerprint reuse.
 *
 * Requires managed stack + provider simulator. Env: BASE_URL, TOKEN, NAMESPACE, RATE, DURATION
 */
import { check } from "k6";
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
import { pollUntil } from "../lib/poll.js";

const JOB_TIMEOUT_MS = Number(__ENV.JOB_TIMEOUT_MS || 120000);
const rate = Math.max(1, RATE);
const timeToSucceeded = new Trend("processing_time_to_succeeded_ms", true);
const wavBytes = open("../../resources/audio/load-short.wav", "b");
const FILE_SIZE_BYTES = wavBytes.byteLength;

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
  putPresigned(grant.url, wavBytes, grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) {
    return;
  }
  const assetId = complete.json().assetId;

  const deadline = Date.now() + JOB_TIMEOUT_MS;
  const ready = pollUntil(
    () => {
      const asset = getAsset(assetId);
      return asset.status === 200 && asset.json().status === "ready";
    },
    { deadlineMs: deadline },
  );
  if (!ready) {
    return;
  }

  const started = Date.now();
  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    schemaVersion: 1,
    params: { profile: "fast", language: "ru" },
  });
  check(created, { "create job accepted": (r) => r.status === 202 || r.status === 200 });
  if (!(created.status === 202 || created.status === 200)) {
    return;
  }
  const jobId = created.json().id;

  let terminal = null;
  pollUntil(
    () => {
      const job = getProcessingJob(assetId, jobId);
      if (job.status !== 200) {
        return false;
      }
      const status = job.json().status;
      if (status === "succeeded" || status === "failed" || status === "cancelled") {
        terminal = job;
        return true;
      }
      return false;
    },
    { deadlineMs: deadline },
  );

  if (terminal !== null) {
    if (terminal.json().status === "succeeded") {
      timeToSucceeded.add(Date.now() - started);
    }
    check(terminal, { "job succeeded": (r) => r.json().status === "succeeded" });
  }
}
