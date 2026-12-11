import http from "k6/http";
import { check } from "k6";

import { BASE_URL, authHeaders } from "./config.js";

export function signParts(uploadId, partNumbers) {
  const response = http.post(
    `${BASE_URL}/api/user/v1/uploads/${uploadId}/parts/sign`,
    JSON.stringify({ partNumbers }),
    {
      headers: authHeaders(),
      tags: { name: "sign_upload_parts" },
    },
  );

  check(response, {
    "sign status is 200": (r) => r.status === 200,
    "sign returns all grants": (r) =>
      r.status === 200 && Array.isArray(r.json()) && r.json().length === partNumbers.length,
  });

  return response;
}

export function prepareUpload(uploadId, body) {
  return http.put(
    `${BASE_URL}/api/user/v1/uploads/${uploadId}`,
    JSON.stringify(body),
    {
      headers: authHeaders(),
      tags: { name: "prepare_upload" },
    },
  );
}

export function completeUpload(uploadId, parts = []) {
  return http.post(
    `${BASE_URL}/api/user/v1/uploads/${uploadId}/complete`,
    JSON.stringify({ parts }),
    {
      headers: authHeaders(),
      tags: { name: "complete_upload" },
    },
  );
}

export function batchGetAssets(assetIds) {
  return http.post(
    `${BASE_URL}/api/user/v1/assets/batch`,
    JSON.stringify({ assetIds }),
    {
      headers: authHeaders(),
      tags: { name: "batch_get_assets" },
    },
  );
}

export function getAsset(assetId) {
  return http.get(`${BASE_URL}/api/user/v1/assets/${assetId}`, {
    headers: authHeaders(),
    tags: { name: "get_asset" },
  });
}

export function createProcessingJob(assetId, body) {
  return http.post(
    `${BASE_URL}/api/user/v1/assets/${assetId}/processing-jobs`,
    JSON.stringify(body),
    {
      headers: authHeaders(),
      tags: { name: "create_processing_job" },
    },
  );
}

export function getProcessingJob(assetId, jobId) {
  return http.get(`${BASE_URL}/api/user/v1/assets/${assetId}/processing-jobs/${jobId}`, {
    headers: authHeaders(),
    tags: { name: "get_processing_job" },
  });
}

export function cancelProcessingJob(assetId, jobId) {
  return http.post(
    `${BASE_URL}/api/user/v1/assets/${assetId}/processing-jobs/${jobId}/cancel`,
    null,
    {
      headers: authHeaders(),
      tags: { name: "cancel_processing_job" },
    },
  );
}

export function putPresigned(url, body, contentType) {
  const headers = {};
  if (contentType) {
    headers["Content-Type"] = contentType;
  }
  return http.put(url, body, {
    headers,
    tags: { name: "presigned_put" },
  });
}
