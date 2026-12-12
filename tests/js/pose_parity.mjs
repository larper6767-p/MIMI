// Node parity harness for the Step 17 pose engine.
//
// The Python test (tests/test_pose_parity.py) feeds a JSON document on stdin
// with the spec, hand library, and cases.  This script runs the JS twin and
// prints its results as JSON.  No dependencies beyond Node 18+.
//
// Usage: node tests/js/pose_parity.mjs < input.json

import {
  validatePose,
  poseToBoneDegrees,
  composeBoneDegrees,
  sampleTimeline,
  limitPoseSpeed,
} from '../../web/studio/pose_engine.js';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));
const { spec, handLibrary, rests = {}, cases = [], timelines = [] } = input;

const results = {};
for (const item of cases) {
  const { pose, warnings } = validatePose(item.pose, spec, { handLibrary });
  results[item.name] = {
    pose,
    warnings,
    bones: poseToBoneDegrees(pose, spec, { handLibrary }),
    composed: composeBoneDegrees(pose, rests[item.name] || {}, spec, {
      handLibrary,
    }),
  };
}

const timelineResults = {};
for (const item of timelines) {
  const samples = item.samples.map((t) =>
    sampleTimeline(item.timeline, t, spec, { handLibrary }),
  );
  let limited = null;
  if (item.speed) {
    limited = [];
    let previous = sampleTimeline(item.timeline, 0, spec, { handLibrary });
    for (const t of item.speed.samples) {
      const current = sampleTimeline(item.timeline, t, spec, { handLibrary });
      previous = limitPoseSpeed(previous, current, item.speed.dt, item.speed.max);
      limited.push(previous);
    }
  }
  timelineResults[item.name] = { samples, limited };
}

process.stdout.write(JSON.stringify({ results, timelines: timelineResults }));
