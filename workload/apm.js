// k6 workload for the remote patient monitoring testbed (Section 3.7 of the thesis).
//
// Open workload model: requests arrive at a fixed rate whatever the response times,
// using k6 constant-arrival-rate executors. One critical alert per nine routine readings.
//
// Environment variables (set by the harness):
//   GATEWAY         base URL of Kong                  (default http://localhost:8000)
//   RATE            total requests per second         (default 20)
//   CRITICAL_SHARE  share of critical requests        (default 0.1)
//   DURATION        test length, e.g. "15m"           (default "2m")
//   SEED            random seed for reproducibility   (default 1)
//
// Every request is recorded in the custom metric 'apm_latency' with tags
//   cls      = critical | routine
//   outcome  = ok | degraded | failed
// The analysis turns these into the request scores q_i of Equation (3.1).

import http from 'k6/http';
import { Trend } from 'k6/metrics';
import { randomSeed } from 'k6';
import exec from 'k6/execution';

const GATEWAY = __ENV.GATEWAY || 'http://localhost:8000';
const RATE = parseFloat(__ENV.RATE || '20');
const CRITICAL_SHARE = parseFloat(__ENV.CRITICAL_SHARE || '0.1');
const DURATION = __ENV.DURATION || '2m';
randomSeed(parseInt(__ENV.SEED || '1', 10));

// Rates are expressed per 10 s so that fractional per-second rates are possible.
const criticalPer10s = Math.max(1, Math.round(RATE * CRITICAL_SHARE * 10));
const routinePer10s = Math.max(1, Math.round(RATE * (1 - CRITICAL_SHARE) * 10));

const latency = new Trend('apm_latency', true);

function vus(per10s) {
  const perSecond = per10s / 10;
  // Enough virtual users to keep the arrival rate even if each request takes up to ~10 s.
  return { pre: Math.max(5, Math.ceil(perSecond * 2)), max: Math.max(20, Math.ceil(perSecond * 12)) };
}
const cv = vus(criticalPer10s);
const rv = vus(routinePer10s);

export const options = {
  discardResponseBodies: false,
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
  scenarios: {
    critical: {
      executor: 'constant-arrival-rate',
      exec: 'critical',
      rate: criticalPer10s,
      timeUnit: '10s',
      duration: DURATION,
      preAllocatedVUs: cv.pre,
      maxVUs: cv.max,
    },
    routine: {
      executor: 'constant-arrival-rate',
      exec: 'routine',
      rate: routinePer10s,
      timeUnit: '10s',
      duration: DURATION,
      preAllocatedVUs: rv.pre,
      maxVUs: rv.max,
    },
  },
};

function randInt(lo, hi) {
  return lo + Math.floor(Math.random() * (hi - lo + 1));
}

function send(cls, hr, spo2) {
  const id = `${cls[0]}-${exec.vu.idInTest}-${exec.scenario.iterationInTest}`;
  const body = JSON.stringify({
    requestId: id,
    patientId: `p${randInt(1, 500)}`,
    cls: cls,
    hr: hr,
    spo2: spo2,
  });
  const res = http.post(`${GATEWAY}/vitals`, body, {
    headers: { 'Content-Type': 'application/json' },
    timeout: '10s',
    tags: { cls: cls },
  });

  let outcome = 'failed';
  if (res.status === 200) {
    try {
      const o = res.json('outcome');
      outcome = o === 'degraded' ? 'degraded' : (o === 'ok' ? 'ok' : 'failed');
    } catch (e) {
      outcome = 'failed';
    }
  }
  latency.add(res.timings.duration, { cls: cls, outcome: outcome });
}

export function critical() {
  // Abnormal vital signs: tachycardia and low oxygen saturation.
  send('critical', randInt(130, 170), randInt(80, 90));
}

export function routine() {
  send('routine', randInt(60, 100), randInt(95, 100));
}
