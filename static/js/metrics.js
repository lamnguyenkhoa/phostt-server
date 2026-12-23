// Measurements for the call replay page. Pure functions, no DOM.

// Lowercase, drop punctuation (keeps Vietnamese letters and digits), split.
export function words(text) {
  return text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
}

// Word error rate: edits needed to turn hyp into ref, per ref word.
export function wer(ref, hyp) {
  if (!ref.length) return hyp.length ? 1 : 0;
  let prev = Array.from({ length: hyp.length + 1 }, (_, j) => j);
  for (let i = 1; i <= ref.length; i++) {
    const cur = [i];
    for (let j = 1; j <= hyp.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ref[i - 1] === hyp[j - 1] ? 0 : 1));
    }
    prev = cur;
  }
  return prev[hyp.length] / ref.length;
}

function commonPrefix(a, b) {
  let n = 0;
  while (n < a.length && n < b.length && a[n] === b[n]) n++;
  return n;
}

export function percentile(values, p) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return round(sorted[Math.min(sorted.length - 1, Math.round((p / 100) * (sorted.length - 1)))]);
}

function round(x, digits = 2) {
  const f = 10 ** digits;
  return Math.round(x * f) / f;
}

// Longest common subsequence of two word lists: pairs [i, j] with a[i] === b[j].
function lcsPairs(a, b) {
  const cols = b.length + 1;
  const table = new Uint16Array((a.length + 1) * cols);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      table[i * cols + j] = a[i] === b[j]
        ? table[(i + 1) * cols + j + 1] + 1
        : Math.max(table[(i + 1) * cols + j], table[i * cols + j + 1]);
    }
  }
  const pairs = [];
  let i = 0, j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { pairs.push([i, j]); i++; j++; }
    else if (table[(i + 1) * cols + j] >= table[i * cols + j + 1]) i++;
    else j++;
  }
  return pairs;
}

// run: { audioSeconds, updates: [{t, audio_sent_s, text}], finalText, finalRequestS,
//        wordTimes: [{word, start, end}], ref: [words] | null }
// speed: playback speed (word times are in audio seconds, update times in wall seconds).
// Adds first_seen_t / stable_t to each word time; returns the metrics.
export function measure(run, speed) {
  const { updates } = run;
  const m = { updates: updates.length };
  const updateWords = updates.map((u) => words(u.text));
  const preview = updateWords.length ? updateWords[updateWords.length - 1] : [];

  const gaps = updates.slice(1).map((u, k) => u.t - updates[k].t);
  m.update_gap_p50_s = percentile(gaps, 50);
  m.update_gap_p95_s = percentile(gaps, 95);

  // Words of an update that the next update changed (the shown text is replaced whole).
  let rewritten = 0;
  for (let k = 1; k < updateWords.length; k++) {
    rewritten += updateWords[k - 1].length - commonPrefix(updateWords[k - 1], updateWords[k]);
  }
  m.words_rewritten = rewritten;
  m.rewrites_per_min = run.audioSeconds ? round(rewritten / (run.audioSeconds / 60), 1) : null;

  const final = run.finalText != null ? words(run.finalText) : null;
  if (run.ref) {
    m.wer_preview = round(wer(run.ref, preview), 3);
    if (final) m.wer_final = round(wer(run.ref, final), 3);
  }
  if (final) {
    m.preview_vs_final = round(wer(final, preview), 3);
    m.final_request_s = run.finalRequestS;
  }

  // Delay per word of the whole-file decode: when it first appeared in the preview, and
  // from when on it stayed. Each update is aligned to those words. The text before the
  // point where an update differs from the previous one keeps its alignment; only the
  // changed tail is aligned again, against words spoken by then.
  const timed = run.wordTimes || [];
  if (timed.length && updates.length) {
    const refWords = timed.map((w) => w.word.toLowerCase());
    const firstSeen = new Array(timed.length).fill(-1);
    const lastMiss = new Array(timed.length).fill(-1);
    let prevWords = [], prevMatch = [];
    updates.forEach((u, k) => {
      const hyp = updateWords[k];
      const keep = commonPrefix(prevWords, hyp);
      const match = prevMatch.slice(0, keep);
      let lastRef = -1;
      for (const r of match) if (r > lastRef) lastRef = r;
      let refEnd = lastRef + 1;
      while (refEnd < timed.length && timed[refEnd].start <= u.audio_sent_s + 1.5) refEnd++;
      const tailMatch = new Array(hyp.length - keep).fill(-1);
      for (const [i, j] of lcsPairs(refWords.slice(lastRef + 1, refEnd), hyp.slice(keep))) {
        tailMatch[j] = lastRef + 1 + i;
      }
      const fullMatch = match.concat(tailMatch);
      const matched = new Set(fullMatch.filter((r) => r >= 0));
      for (let i = 0; i < timed.length; i++) {
        if (matched.has(i)) {
          if (firstSeen[i] < 0) firstSeen[i] = k;
        } else {
          lastMiss[i] = k;
        }
      }
      prevWords = hyp;
      prevMatch = fullMatch;
    });

    const first = [], stable = [];
    let missed = 0;
    const last = updates.length - 1;
    timed.forEach((w, i) => {
      const spokenEnd = w.end / speed;
      if (firstSeen[i] < 0) { missed++; return; }
      w.first_seen_t = updates[firstSeen[i]].t;
      first.push(w.first_seen_t - spokenEnd);
      if (lastMiss[i] < last) {
        w.stable_t = updates[lastMiss[i] + 1].t;
        stable.push(w.stable_t - spokenEnd);
      }
    });
    m.word_delay_p50_s = percentile(first, 50);
    m.word_delay_p95_s = percentile(first, 95);
    m.stable_delay_p50_s = percentile(stable, 50);
    m.stable_delay_p95_s = percentile(stable, 95);
    m.words_never_previewed = missed;
    m.words_total = timed.length;
  }
  return m;
}
