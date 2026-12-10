/**
 * Burst: many jobs in a short window (shared-iterations).
 */
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import {
  completeUpload,
  createProcessingJob,
  getAsset,
  getProcessingJob,
  prepareUpload,
  putPresigned,
} from "../lib/media.js";
import { pollUntil } from "../lib/poll.js";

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
  pollUntil(
    () => {
      const asset = getAsset(assetId);
      return asset.status === 200 && asset.json().status === "ready";
    },
    { deadlineMs: deadline },
  );

  const created = createProcessingJob(assetId, {
    operation: "transcribe",
    schemaVersion: 1,
    params: { profile: "fast", language: "ru" },
  });
  if (!(created.status === 202 || created.status === 200)) return;
  const jobId = created.json().id;
  pollUntil(
    () => {
      const job = getProcessingJob(assetId, jobId);
      return (
        job.status === 200 && ["succeeded", "failed", "cancelled"].includes(job.json().status)
      );
    },
    { deadlineMs: deadline },
  );
}
