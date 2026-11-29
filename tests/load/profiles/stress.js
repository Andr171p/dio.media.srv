export const options = {
  scenarios: {
    stress: {
      executor: "ramping-arrival-rate",
      startRate: 100,
      timeUnit: "1s",
      preAllocatedVUs: 100,
      maxVUs: 500,
      stages: [
        { target: 100, duration: "1m" },
        { target: 250, duration: "2m" },
        { target: 500, duration: "2m" },
        { target: 100, duration: "1m" },
      ],
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
  },
};
