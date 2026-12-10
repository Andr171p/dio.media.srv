/**
 * Longer audio / accurate profile — stress chunking & async path.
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

const FILE_SIZE_BYTES = Number(__ENV.FILE_SIZE_BYTES || 64000);
const JOB_TIMEOUT_MS = Number(__ENV.JOB_TIMEOUT_MS || 300000);
const rate = Math.max(1, Math.min(RATE, 5));
const timeToSucceeded = new Trend("processing_long_succeeded_ms", true);

export const options = {
  scenarios: {
    processing_long: {
      executor: "constant-arrival-rate",
      rate,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(3, rate * 4),
      maxVUs: Math.max(15, rate * 10),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.15"],
  },
};

const payload = "x".repeat(FILE_SIZE_BYTES);

export default function () {
  const uploadId = uuidv4();
  const prepare = prepareUpload(uploadId, {
    filename: `long-${uploadId}.wav`,
    sizeBytes: FILE_SIZE_BYTES,
    contentType: "audio/wav",
  });
  if (prepare.status !== 201) return;
  const grant = prepare.json().grant;
  putPresigned(grant.url, payload, grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) return;
  const assetId = complete.json().assetId;

  const deadline = Date.now() + JOB_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const asset = getAsset(assetId);
    if (asset.status === 200 && asset.json().status === "ready") break;
    sleep(0.5);
  }

  const started = Date.now();
  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    params: { profile: "accurate", language: "ru", wordTimestamps: true },
  });
  check(created, { "create long job": (r) => r.status === 202 || r.status === 200 });
  if (!(created.status === 202 || created.status === 200)) return;
  const jobId = created.json().id;

  while (Date.now() < deadline) {
    const job = getProcessingJob(assetId, jobId);
    if (job.status === 200 && ["succeeded", "failed", "cancelled"].includes(job.json().status)) {
      if (job.json().status === "succeeded") timeToSucceeded.add(Date.now() - started);
      return;
    }
    sleep(0.5);
  }
}
