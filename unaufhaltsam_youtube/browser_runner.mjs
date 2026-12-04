// AI-vs-THE-WALL V1: screenshot perception and browser mouse only.
// No DOM identity, element attributes, page.evaluate, injected scripts or game state.
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { classifyFirebaseRequest } from "./firebase_guard.mjs";

const args = Object.fromEntries(process.argv.slice(2).map((arg) => {
  const [key, ...value] = arg.replace(/^--/, "").split("=");
  return [key, value.join("=")];
}));
const { attempt: attemptId, output: outputDir, url: gameUrl } = args;
const timeoutSeconds = Number(args.timeout || 180);
const requestedPollMs = Number(args["poll-ms"] || 80);
const pollMs = [70, 80].includes(requestedPollMs) ? requestedPollMs : 80;
const strategy = args.strategy || "visual_v1";
if (!attemptId || !outputDir || !gameUrl || strategy !== "visual_v1") {
  throw new Error("FAIRNESS_FAIL: visual_v1 is the only permitted strategy");
}
const HARD_CAP = 30;
const root = path.resolve(outputDir);
const runnerPath = fileURLToPath(import.meta.url);
const observer = path.join(path.dirname(runnerPath), "screen_vision.py");
fs.mkdirSync(root, { recursive: true });
const evidenceDir = path.join(root, `${attemptId}-evidence`);
fs.mkdirSync(evidenceDir, { recursive: true });
const events = [];
const started = Date.now();
let browser, context, page, video;
let leaderboardWriteAttempted = false;
let result;
let roundsCompleted = 0;

function sha(bytes) { return createHash("sha256").update(bytes).digest("hex"); }
function event(type, details = {}) {
  events.push({ at: new Date().toISOString(), type, ...details });
}
async function screenshot(label) {
  const file = path.join(evidenceDir, `${String(events.length).padStart(5, "0")}-${label}.png`);
  const bytes = await page.screenshot({ path: file });
  event("frame", { label, sha256: sha(bytes), file: path.basename(file) });
  return file;
}
function vision(file, centers, trackOnly = false) {
  const visionArgs = [observer, file, JSON.stringify(centers || [])];
  if (trackOnly) visionArgs.push("--track");
  return JSON.parse(execFileSync("python", visionArgs, { encoding: "utf8", timeout: 8000 }));
}
function visibleText(file) {
  return execFileSync("tesseract", [file, "stdout"], { encoding: "utf8", timeout: 10000 }).toUpperCase();
}
function sameCells(a, b) {
  return a.length === b.length && a.every((point, i) => Math.hypot(point[0] - b[i][0], point[1] - b[i][1]) < 16);
}

async function playRound(round, deadline) {
  // The focus and all click targets are obtained from screenshots alone.
  const roundStarted = performance.now();
  // A fixed delay after clicking Start/after a hit is not proof the board is ready.
  // Wait for a real screenshot showing both the marker and the expected visual grid.
  let initial;
  const focusDeadline = Math.min(deadline, Date.now() + 2500);
  do {
    const file = await screenshot(`round-${round}-focus`);
    initial = vision(file);
    if (initial.focus && initial.cells.length === round + 2) break;
    await page.waitForTimeout(35);
  } while (Date.now() < focusDeadline);
  if (!initial.focus || initial.cells.length !== round + 2) {
    throw new Error(`FAIRNESS_FAIL: focus or box grid not visible (round=${round}, visible_boxes=${initial.cells.length})`);
  }
  const cells = initial.cells;
  let target = cells.findIndex(([x, y]) => Math.hypot(x - initial.focus[0], y - initial.focus[1]) < 20);
  if (target < 0) throw new Error("FAIRNESS_FAIL: marked box cannot be located visually");
  event("focus_observed", { round, cells, target });
  let baseline = null;
  let moving = null;
  let swaps = 0;
  let frameCount = 0;
  let previousCapture = performance.now();
  let longestGap = 0;
  const motionTrace = [];
  while (Date.now() < deadline) {
    await page.waitForTimeout(Math.max(0, pollMs - (performance.now() - previousCapture)));
    const frameStarted = performance.now();
    longestGap = Math.max(longestGap, frameStarted - previousCapture);
    previousCapture = frameStarted;
    const file = await screenshot(`round-${round}-track`);
    // Confirm the entire grid until the focus overlay is gone and the cards
    // are visibly back in their original slots. Do not expect blank card faces.
    const observation = vision(file, cells, Boolean(baseline));
    frameCount++;
    if (!baseline) {
      if (!observation.focus && sameCells(observation.cells, cells)) {
        baseline = observation.white_ratios;
        event("baseline_observed", { round, white_ratios: baseline });
      }
      continue;
    }
    const changed = observation.white_ratios.map((ratio, i) => baseline[i] - ratio > 0.20 ? i : -1).filter(i => i >= 0);
    if (process.env.PUBLISH_MODE === "dry_run") {
      motionTrace.push({ ms: Math.round(frameStarted - roundStarted), changed,
        white: observation.white_ratios.map(ratio => Math.round(ratio * 100)) });
      if (motionTrace.length > 12) motionTrace.shift();
    }
    if (changed.length === 2 && !moving) {
      moving = changed;
      event("visual_motion", { round, endpoints: moving, frame_sha256: sha(fs.readFileSync(file)) });
    } else if (moving && changed.length === 0) {
      if (moving.includes(target)) target = moving.find(i => i !== target);
      swaps++;
      event("visual_swap_complete", { round, endpoints: moving, tracked_target: target });
      moving = null;
      baseline = observation.white_ratios;
    } else if (changed.length > 2) {
      if (process.env.PUBLISH_MODE === "dry_run") {
        console.error("VISUAL_MOTION_DEBUG", JSON.stringify({ round, cells, target, moving, swaps,
          max_gap_ms: Math.round(longestGap), baseline: baseline.map(ratio => Math.round(ratio * 100)),
          recent: motionTrace }));
      }
      throw new Error(`FAIRNESS_FAIL: ambiguous visual motion; abstaining (round=${round}, swaps=${swaps})`);
    }
    if (frameCount % 5 === 0) {
      const words = visibleText(file);
      if (/PICK THE EDDIE BOX|PICK THE EDDIE|PICK.*FOCUS/.test(words)) {
        if (moving || !swaps || changed.length) {
          throw new Error(`FAIRNESS_FAIL: incomplete swap trace (round=${round}, frames=${frameCount}, swaps=${swaps}, max_gap_ms=${Math.round(longestGap)})`);
        }
        const [x, y] = cells[target];
        const screenshot_sha256 = sha(fs.readFileSync(file));
        event("visual_choice", { round, level: round + 2, x, y, swaps, screenshot_sha256,
          poll_ms: pollMs, reaction_ms: Math.round(performance.now() - frameStarted),
          round_elapsed_ms: Math.round(performance.now() - roundStarted) });
        await page.mouse.click(x, y);
        return;
      }
    }
  }
  throw new Error(`FAIRNESS_FAIL: round timed out without a fully observed choice (round=${round}, frames=${frameCount}, baseline=${Boolean(baseline)}, swaps=${swaps}, active_motion=${Boolean(moving)}, max_gap_ms=${Math.round(longestGap)})`);
}

try {
  const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined;
  browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  context = await browser.newContext({
    serviceWorkers: "block",
    viewport: { width: 1080, height: 1920 },
    recordVideo: { dir: root, size: { width: 1080, height: 1920 } }, locale: "en-US",
  });
  await context.route("**/*", async route => {
    const request = route.request();
    const kind = classifyFirebaseRequest(request.method(), request.url());
    if (!kind) return route.continue();
    if (kind === "leaderboard_write_blocked") leaderboardWriteAttempted = true;
    if (!events.some(item => item.type === kind)) event(kind, { method: request.method() });
    await route.abort("blockedbyclient");
  });
  page = await context.newPage();
  video = page.video();
  page.on("dialog", dialog => dialog.dismiss());
  await page.goto(gameUrl, { waitUntil: "domcontentloaded", timeout: 60000 });
  event("game_opened", { url: page.url(), strategy, poll_ms: pollMs });
  const deny = page.getByRole("button", { name: /^(nur notwendige|necessary only|reject all)$/i });
  try { await deny.waitFor({ state: "visible", timeout: 2500 }); } catch (error) {
    if (error?.name !== "TimeoutError") throw error;
  }
  if (await deny.isVisible()) await deny.click();
  await screenshot("before-start");
  // Only the visible entry control; game choices still use screenshot pixels.
  const start = page.getByRole("button", { name: /^start$/i });
  try {
    await start.click({ timeout: 15000 });
  } catch (error) {
    const expected = new URL(gameUrl);
    const actual = new URL(page.url());
    if (actual.origin === expected.origin && actual.pathname === expected.pathname) {
      await screenshot("start-button-failure");
    }
    throw error;
  }
  let failed = false;
  let capReached = false;
  let wallReached = false;
  let completed = false;
  const deadline = started + timeoutSeconds * 1000;
  while (Date.now() < deadline && roundsCompleted + 2 < HARD_CAP) {
    await playRound(roundsCompleted, deadline);
    let terminal = false;
    for (let wait = 0; wait < 30 && Date.now() < deadline; wait++) {
      await page.waitForTimeout(130);
      const file = await screenshot("result");
      const words = visibleText(file);
      if (/RUN ENDED|RESULT.*BOXES/.test(words)) {
        event("visible_miss", { level: roundsCompleted + 2, frame_sha256: sha(fs.readFileSync(file)) });
        failed = true; terminal = true; break;
      }
      if (/HIT.*CONTINUE/.test(words)) {
        roundsCompleted++;
        event("visible_hit", { roundsCompleted, frame_sha256: sha(fs.readFileSync(file)) });
        if (roundsCompleted + 2 >= HARD_CAP) {
          capReached = true;
          wallReached = true;
          completed = true;
          event("wall_reached", { reachedBoxes: HARD_CAP });
        }
        terminal = true;
        break;
      }
    }
    if (!terminal) throw new Error("FAIRNESS_FAIL: result cannot be read from video frames");
    if (failed || completed) break;
  }
  if (!failed && !completed) throw new Error("FAIRNESS_FAIL: timed out before a visible result");
  const reachedBoxes = roundsCompleted + 2;
  const finalFrame = await screenshot("final");
  event("run_result", { reachedBoxes, failed, wallReached, completed, capReached, final_frame_sha256: sha(fs.readFileSync(finalFrame)) });
  result = {
    attempt_id: attemptId, timestamp: new Date(started).toISOString(), reached_boxes: reachedBoxes,
    rounds_completed: roundsCompleted, duration_seconds: Math.round((Date.now() - started) / 10) / 100,
    failed, wall_reached: wallReached, completed, cap_reached: capReached,
    recording_path: "", strategy, leaderboard_untouched: !leaderboardWriteAttempted,
    fairness_passed: !leaderboardWriteAttempted, evidence_path: "", evidence_sha256: "", recording_sha256: "",
    game_url: page.url(), bot_version: "AI-vs-THE-WALL-V1",
    browser_version: browser.version(), runtime_version: process.version,
    runner_sha256: sha(fs.readFileSync(runnerPath)),
    vision_sha256: sha(fs.readFileSync(observer)),
  };
} catch (error) {
  event("run_error", { level: roundsCompleted + 2, poll_ms: pollMs, reason: String(error?.message ?? error).slice(0, 300) });
  throw error;
} finally {
  if (context) await context.close();
  const rawPath = video ? await video.path() : null;
  if (browser) await browser.close();
  const logPath = path.join(evidenceDir, "events.jsonl");
  fs.writeFileSync(logPath, events.map(item => JSON.stringify(item)).join("\n") + "\n");
  if (result && rawPath) {
    const recordingPath = path.join(root, `${attemptId}.webm`);
    if (path.resolve(rawPath) !== path.resolve(recordingPath)) fs.renameSync(rawPath, recordingPath);
    result.recording_path = recordingPath;
    result.recording_sha256 = sha(fs.readFileSync(recordingPath));
    result.evidence_path = logPath;
    result.evidence_sha256 = sha(fs.readFileSync(logPath));
    fs.writeFileSync(path.join(root, `${attemptId}.json`), JSON.stringify(result, null, 2) + "\n");
    process.stdout.write(JSON.stringify(result) + "\n");
  }
}
if (leaderboardWriteAttempted) process.exitCode = 4;
