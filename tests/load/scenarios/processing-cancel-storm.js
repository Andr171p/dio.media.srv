/**
 * Cancellation storm: create jobs then cancel while RUNNING/PENDING.
 */
import { check, sleep } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import { DURATION, RATE } from "../lib/config.js";
import {
  cancelProcessingJob,
  completeUpload,
  createProcessingJob,
  getAsset,
  getProcessingJob,
  prepareUpload,
  putPresigned,
} from "../lib/media.js";

const rate = Math.max(1, RATE);

export const options = {
  scenarios: {
    cancel_storm: {
      executor: "constant-arrival-rate",
      rate,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(5, rate * 3),
      maxVUs: Math.max(30, rate * 8),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.25"],
  },
};

export default function () {
  const uploadId = uuidv4();
  const payload = "x".repeat(4096);
  const prepare = prepareUpload(uploadId, {
    filename: `cancel-${uploadId}.wav`,
    sizeBytes: 4096,
    contentType: "audio/wav",
  });
  if (prepare.status !== 201) return;
  putPresigned(prepare.json().grant.url, payload, prepare.json().grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) return;
  const assetId = complete.json().assetId;

  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    const asset = getAsset(assetId);
    if (asset.status === 200 && asset.json().status === "ready") break;
    sleep(0.3);
  }

  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    params: { profile: "fast", language: "ru" },
  });
  if (!(created.status === 202 || created.status === 200)) return;
  const jobId = created.json().id;
  sleep(0.2);
  const cancelled = cancelProcessingJob(assetId, jobId);
  check(cancelled, { "cancel accepted": (r) => r.status === 200 || r.status === 202 });

  while (Date.now() < deadline) {
    const job = getProcessingJob(assetId, jobId);
    if (job.status === 200 && ["succeeded", "failed", "cancelled"].includes(job.json().status)) return;
    sleep(0.4);
  }
}
