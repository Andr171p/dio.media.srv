/**
 * Burst: many jobs in a short window (shared-iterations).
 */
import { sleep } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import {
  completeUpload,
  createProcessingJob,
  getAsset,
  getProcessingJob,
  prepareUpload,
  putPresigned,
} from "../lib/media.js";

const ITERATIONS = Number(__ENV.ITERATIONS || 100);
const VUS = Number(__ENV.VUS || 20);
const wavBytes = open("../../resources/audio/load-short.wav", "b");

export const options = {
  scenarios: {
    burst: {
      executor: "shared-iterations",
      vus: VUS,
      iterations: ITERATIONS,
      maxDuration: "10m",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.2"],
  },
};

export default function () {
  const uploadId = uuidv4();
  const prepare = prepareUpload(uploadId, {
    filename: `burst-${uploadId}.wav`,
    sizeBytes: wavBytes.byteLength,
    contentType: "audio/wav",
  });
  if (prepare.status !== 201) return;
  putPresigned(prepare.json().grant.url, wavBytes, prepare.json().grant.headers["Content-Type"]);
  const complete = completeUpload(uploadId, []);
  if (complete.status !== 200) return;
  const assetId = complete.json().assetId;

  const deadline = Date.now() + 120000;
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
  while (Date.now() < deadline) {
    const job = getProcessingJob(assetId, jobId);
    if (job.status === 200 && ["succeeded", "failed", "cancelled"].includes(job.json().status)) return;
    sleep(0.4);
  }
}
