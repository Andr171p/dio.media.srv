/**
 * OCR system load against ManagedStack + Provider Simulator (no paid OCR).
 * Each iteration uploads a new asset before requesting OCR.
 *
 * Env: BASE_URL, TOKEN, NAMESPACE, RATE, DURATION, JOB_TIMEOUT_MS
 */
import { check } from "k6";
import { Rate, Trend } from "k6/metrics";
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
const timeToSucceeded = new Trend("ocr_time_to_succeeded_ms", true);
const succeeded = new Rate("ocr_iterations_succeeded");
const pngBytes = open("../../benchmarks/ocr/datasets/dios-ocr-v1/images/1c-001.png", "b");
const FILE_SIZE_BYTES = pngBytes.byteLength;

export const options = {
  scenarios: {
    processing_ocr: {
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
    ocr_iterations_succeeded: ["rate==1"],
    ocr_time_to_succeeded_ms: ["p(95)<120000"],
  },
};

export default function () {
  succeeded.add(runOcr() === true);
}

function runOcr() {
  const uploadId = uuidv4();
  const nonce = uuidv4();
  const prepare = prepareUpload(uploadId, {
    filename: `ocr-${nonce}.png`,
    sizeBytes: FILE_SIZE_BYTES,
    contentType: "image/png",
  });
  if (prepare.status !== 201) {
    return;
  }
  const grant = prepare.json().grant;
  putPresigned(grant.url, pngBytes, grant.headers["Content-Type"]);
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
    operation: "ocr",
    schemaVersion: 1,
    params: { mode: "fast", languages: ["en", "ru"] },
  });
  if (![200, 201, 202].includes(created.status)) {
    return;
  }
  const jobId = created.json().id;

  const done = pollUntil(
    () => {
      const job = getProcessingJob(assetId, jobId);
      if (job.status !== 200) {
        return false;
      }
      const status = job.json().status;
      return status === "succeeded" || status === "failed" || status === "cancelled";
    },
    { deadlineMs: deadline },
  );
  if (!done) {
    return;
  }

  const finalJob = getProcessingJob(assetId, jobId);
  const status = finalJob.json().status;
  check(finalJob, {
    "ocr job succeeded": () => status === "succeeded",
  });
  if (status === "succeeded") {
    timeToSucceeded.add(Date.now() - started);
    return true;
  }
}
