// The phone-line settings panel, shared by the mic page and the replay page.
//
// mountPhoneSettings(fieldset, { hint }) fills an empty <fieldset> and returns:
//   panel.settings()         current values, as buildFrontEnd / PhoneLine take them
//   panel.describe()         the same, for saving in a report
//   panel.noiseFileBuffer    the decoded noise file, if one was chosen
//   panel.validate()         an error message, or "" when ready
//   panel.onInput(cb)        cb(settings) while a slider moves
//   panel.onChange(cb)       cb(settings) when a slider is released

export function mountPhoneSettings(fieldset, { hint = "" } = {}) {
  fieldset.classList.add("phone-settings");
  fieldset.innerHTML = `
    <legend>Phone line simulation</legend>
    <div class="row"><label>Codec</label>
      <select data-k="codec">
        <option value="mulaw">G.711 μ-law, 8 kHz</option>
        <option value="none">None (8 kHz phone band only)</option>
      </select></div>
    <div class="row"><label>Packet loss</label>
      <input type="range" data-k="loss" min="0" max="10" step="0.5" value="2" /><output data-k="loss-out"></output></div>
    <div class="row"><label>Mic level</label>
      <input type="range" data-k="gain" min="-18" max="18" step="1" value="0" /><output data-k="gain-out"></output></div>
    <div class="row"><label>Background noise</label>
      <select data-k="noise">
        <option value="none">None</option>
        <option value="hiss">Hiss (white)</option>
        <option value="rumble">Rumble (brown, traffic-like)</option>
        <option value="file">From an audio file…</option>
      </select>
      <input type="file" data-k="noise-file" accept="audio/*" hidden /></div>
    <div class="row"><label>Noise level</label>
      <input type="range" data-k="noise-level" min="-50" max="-6" step="1" value="-30" /><output data-k="noise-level-out"></output></div>
    <p class="hint"></p>`;
  fieldset.querySelector(".hint").textContent = hint;

  const el = (k) => fieldset.querySelector(`[data-k="${k}"]`);
  const codec = el("codec"), loss = el("loss"), gain = el("gain");
  const noise = el("noise"), noiseFile = el("noise-file"), noiseLevel = el("noise-level");
  const inputCallbacks = [], changeCallbacks = [];

  const panel = {
    noiseFileBuffer: null,
    noiseFileError: "",
    settings() {
      return {
        codec: codec.value,
        lossPercent: Number(loss.value),
        micLevelDb: Number(gain.value),
        noise: noise.value,
        noiseLevelDb: Number(noiseLevel.value),
      };
    },
    describe() {
      const s = panel.settings();
      if (s.noise === "file") s.noise = `file:${noiseFile.files[0]?.name}`;
      return s;
    },
    validate() {
      if (noise.value !== "file") return "";
      if (panel.noiseFileError) return panel.noiseFileError;
      return panel.noiseFileBuffer ? "" : "choose a noise audio file first (or pick another noise type)";
    },
    onInput(cb) { inputCallbacks.push(cb); },
    onChange(cb) { changeCallbacks.push(cb); },
  };

  function showValues() {
    el("loss-out").textContent = `${loss.value}%`;
    el("gain-out").textContent = `${gain.value > 0 ? "+" : ""}${gain.value} dB`;
    el("noise-level-out").textContent = `${noiseLevel.value} dBFS`;
  }
  for (const input of [loss, gain, noiseLevel]) {
    input.addEventListener("input", () => {
      showValues();
      inputCallbacks.forEach((cb) => cb(panel.settings()));
    });
    input.addEventListener("change", () => changeCallbacks.forEach((cb) => cb(panel.settings())));
  }
  noise.addEventListener("change", () => { noiseFile.hidden = noise.value !== "file"; });
  noiseFile.addEventListener("change", async () => {
    panel.noiseFileBuffer = null;
    panel.noiseFileError = "";
    const file = noiseFile.files[0];
    if (!file) return;
    try {
      panel.noiseFileBuffer = await new OfflineAudioContext(1, 1, 48000).decodeAudioData(await file.arrayBuffer());
    } catch (err) {
      panel.noiseFileError = `could not decode the noise file: ${err.message}`;
    }
  });
  showValues();
  return panel;
}
