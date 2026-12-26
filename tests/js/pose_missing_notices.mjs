// Node harness for Step 19 missing-bone notices in the JS pose engine.
// Mirrors the Python pose_to_bone_degrees / compose_bone_degrees calls with an
// explicit model bone set and reports both numeric output and notices.

import {
  poseToBoneDegrees,
  composeBoneDegrees,
} from '../../web/studio/pose_engine.js';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));
const available = new Set(input.available);
const notices = [];
const poseNotices = [];
const bones = poseToBoneDegrees(input.pose, input.spec, {
  handLibrary: input.handLibrary,
  available,
  notices: poseNotices,
});
const composed = composeBoneDegrees(input.pose, input.rest || {}, input.spec, {
  handLibrary: input.handLibrary,
  available,
  notices,
});
process.stdout.write(JSON.stringify({ bones, composed, poseNotices, notices }));
