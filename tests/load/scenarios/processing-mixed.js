/**
 * Mixed workload: 80% short/fast, 20% long/accurate.
 */
import { sleep } from "k6";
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

const rate = Math.max(1, RATE);

export const options = {
  scenarios: {
    mixed: {
      executor: "constant-arrival-rate",
      rate,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(8, rate * 4),
      maxVUs: Math.max(40, rate * 10),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.15"],
  },
};

export default function () {
  const long = Math.random() < 0.2;
  const size = long ? 48000 : 3200;
  const profile = long ? "accurate" : "fast";
  const uploadId = uuidv4();
  const payload = "x".repeat(size);

  const prepare = prepareUpload(uploadId, {
    filename: `mixed-${uploadId}.wav`,
    sizeBytes: size,
    contentType: "audio/wav",
  });
  if (prepare.status !== 201) return;
  putPresigned(prepare.json().grant.url, payload, prepare.json().grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) return;
  const assetId = complete.json().assetId;

  const deadline = Date.now() + (long ? 300000 : 120000);
  while (Date.now() < deadline) {
    const asset = getAsset(assetId);
    if (asset.status === 200 && asset.json().status === "ready") break;
    sleep(0.4);
  }

  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    params: { profile, language: "ru", wordTimestamps: long },
  });
  if (!(created.status === 202 || created.status === 200)) return;
  const jobId = created.json().id;
  while (Date.now() < deadline) {
    const job = getProcessingJob(assetId, jobId);
    if (job.status === 200 && ["succeeded", "failed", "cancelled"].includes(job.json().status)) return;
    sleep(0.5);
  }
}
