(() => {
  const root = document.getElementById("personal-voice-pilot");
  if (!root?.dataset.api) return;

  const endpoint = new URL(root.dataset.api, window.location.href);
  if (endpoint.origin !== window.location.origin || endpoint.search || endpoint.hash) return;
  const jobs = endpoint.href.replace(/\/$/, "");
  const limits = {
    consent: { seconds: 10, minimum: 1, bytes: 1024 ** 2 },
    sample: { seconds: 15, minimum: 5, bytes: 2 * 1024 ** 2 },
  };
  const available = window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder;

  root.innerHTML = `
    <details class="personal-voice">
      <summary>Hear it in my voice</summary>
      <div class="personal-voice-body">
        <p>Create a short AI-narrated excerpt of the track association lesson using your voice.</p>
        <p id="personal-voice-privacy">Your recordings stay on this page until you choose Generate. The private
          runner deletes them when the job finishes. The finished preview expires after 20 minutes.</p>
        <form class="personal-voice-form" novalidate aria-describedby="personal-voice-privacy">
          <label class="personal-voice-invite">Pilot invite code
            <input type="password" name="invite" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="128" required>
          </label>
          <label class="personal-voice-consent">
            <input type="checkbox" name="own" required>
            <span>This is my voice and I give permission to synthesize it for this private lesson preview.</span>
          </label>
          <div class="personal-voice-recordings">
            <section class="personal-voice-recording" data-clip="consent" aria-labelledby="personal-consent-heading">
              <h4 id="personal-consent-heading">Spoken consent</h4>
              <p id="personal-consent-prompt">Say “I give Chatterguru permission to use my voice for this lesson preview.”</p>
              <button type="button" class="button secondary" aria-describedby="personal-consent-prompt">Record consent</button>
              <audio controls preload="metadata" hidden aria-label="Review spoken consent"></audio>
            </section>
            <section class="personal-voice-recording" data-clip="sample" aria-labelledby="personal-sample-heading">
              <h4 id="personal-sample-heading">Voice sample</h4>
              <p id="personal-sample-prompt">Read at a comfortable pace for 10 to 15 seconds. “When two tracks cross,
                their positions can get close together. A tracker compares the new measurements with both
                predictions and then chooses which measurements belong to each track.”</p>
              <button type="button" class="button secondary" aria-describedby="personal-sample-prompt">Record sample</button>
              <audio controls preload="metadata" hidden aria-label="Review voice sample"></audio>
            </section>
          </div>
          <div class="personal-voice-actions">
            <button type="submit">Generate my preview</button>
            <button type="button" class="button secondary" data-clear hidden>Clear recordings</button>
          </div>
        </form>
        <p class="personal-voice-status" role="status" aria-live="polite" aria-atomic="true"></p>
        <section class="personal-voice-result" aria-labelledby="personal-voice-result-heading" hidden>
          <h4 id="personal-voice-result-heading">Your personalized excerpt</h4>
          <p>AI narration synthesized from your recording.</p>
          <video controls playsinline preload="metadata" aria-label="Personalized lesson excerpt"></video>
          <label class="personal-voice-speed">Playback speed
            <select>
              <option value="1">1×</option>
              <option value="1.25">1.25×</option>
              <option value="1.5">1.5×</option>
              <option value="2">2×</option>
            </select>
          </label>
          <button type="button" class="button secondary" data-delete-preview>Delete my preview</button>
        </section>
      </div>
    </details>`;

  const panel = root.querySelector("details");
  const form = root.querySelector("form");
  const invite = form.elements.invite;
  const own = form.elements.own;
  const submitButton = form.querySelector("[type=submit]");
  const clearButton = form.querySelector("[data-clear]");
  const deleteButton = root.querySelector("[data-delete-preview]");
  const status = root.querySelector("[role=status]");
  const result = root.querySelector(".personal-voice-result");
  const player = result.querySelector("video");
  const rate = result.querySelector("select");
  const founder = document.querySelector("#lesson-nearest-neighbour video");
  const labels = { consent: "consent", sample: "sample" };
  const clips = {};
  const buttons = {};
  const audio = {};
  let capture = null;
  let attempt = null;
  let resultUrls = [];

  for (const name of Object.keys(limits)) {
    const section = root.querySelector(`[data-clip=${name}]`);
    buttons[name] = section.querySelector("button");
    audio[name] = section.querySelector("audio");
  }

  function show(message) {
    status.textContent = message;
  }

  function refresh() {
    const invited = Boolean(invite.value.trim() && own.checked);
    form.hidden = Boolean(attempt?.ready);
    invite.disabled = Boolean(attempt);
    own.disabled = Boolean(attempt);
    for (const name of Object.keys(limits)) {
      const active = capture?.name === name;
      buttons[name].disabled = !available || !invited || Boolean(attempt) ||
        Boolean(capture && (!active || !capture.recorder));
      buttons[name].textContent = active ? (capture.recorder ? "Stop recording" : "Opening microphone…")
        : `${clips[name] ? "Re-record" : "Record"} ${labels[name]}`;
      audio[name].hidden = !clips[name] || Boolean(capture);
    }
    submitButton.disabled = !available || !invited || Boolean(attempt || capture) || !clips.consent || !clips.sample;
    clearButton.hidden = !attempt && !capture && !clips.consent && !clips.sample;
    clearButton.disabled = Boolean(attempt?.cancelled);
    clearButton.textContent = attempt || capture ? "Cancel" : "Clear recordings";
  }

  function clearClip(name) {
    if (!clips[name]) return;
    audio[name].pause();
    audio[name].removeAttribute("src");
    audio[name].load();
    audio[name].hidden = true;
    URL.revokeObjectURL(clips[name].url);
    delete clips[name];
  }

  function releaseRecording(recording) {
    clearTimeout(recording.timer);
    recording.stream?.getTracks().forEach(track => track.stop());
  }

  function discardCapture() {
    if (!capture) return;
    const recording = capture;
    capture = null;
    if (recording.recorder?.state === "recording") recording.recorder.stop();
    releaseRecording(recording);
  }

  async function record(name) {
    if (capture?.name === name && capture.recorder?.state === "recording") {
      capture.recorder.stop();
      return;
    }
    if (capture || attempt || !own.checked || !invite.value.trim()) return;
    Object.values(audio).forEach(element => element.pause());
    founder?.pause();
    const recording = { name, recorder: null, stream: null, timer: null };
    capture = recording;
    show("Waiting for microphone permission.");
    refresh();
    try {
      recording.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (capture !== recording) {
        releaseRecording(recording);
        return;
      }
      const mimeType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find(
        type => MediaRecorder.isTypeSupported?.(type),
      );
      const recorder = new MediaRecorder(recording.stream, mimeType ? { mimeType } : undefined);
      const chunks = [];
      recorder.addEventListener("dataavailable", event => {
        if (event.data.size > 0) chunks.push(event.data);
      });
      recorder.addEventListener("error", () => {
        if (capture !== recording) return;
        discardCapture();
        show("Recording ended early. Try recording again.");
        refresh();
      });
      recorder.addEventListener("stop", () => {
        releaseRecording(recording);
        if (capture !== recording) return;
        capture = null;
        const blob = new Blob(chunks, { type: recorder.mimeType || chunks[0]?.type });
        if (performance.now() - recording.startedAt < limits[name].minimum * 1000) {
          show(`Record at least ${limits[name].minimum} seconds for the ${labels[name]} clip.`);
          refresh();
          return;
        }
        if (!blob.size || blob.size > limits[name].bytes) {
          show("The recording was empty or too large. Try recording again.");
          refresh();
          return;
        }
        clearClip(name);
        const url = URL.createObjectURL(blob);
        clips[name] = { blob, url };
        audio[name].src = url;
        audio[name].hidden = false;
        show(`Your ${labels[name]} recording is ready to review.`);
        refresh();
      });
      recording.recorder = recorder;
      recording.startedAt = performance.now();
      recorder.start();
      recording.timer = setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, limits[name].seconds * 1000);
      show(`Recording ${labels[name]}. Select Stop recording when you finish.`);
      refresh();
    } catch {
      releaseRecording(recording);
      if (capture !== recording) return;
      capture = null;
      show("Microphone access is unavailable. Check your browser permissions and try again.");
      refresh();
    }
  }

  function base64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.addEventListener("load", () => resolve(String(reader.result).split(",", 2)[1]), { once: true });
      reader.addEventListener("error", () => reject(new Error("Could not read the recording.")), { once: true });
      reader.readAsDataURL(blob);
    });
  }

  async function request(path, key, options = {}) {
    const response = await fetch(path, {
      ...options,
      cache: "no-store",
      redirect: "error",
      credentials: "same-origin",
      headers: { ...options.headers, Authorization: `Bearer ${key}` },
    });
    if (!response.ok) {
      const messages = {
        400: "The runner could not use these recordings. Check them and try again.",
        401: "The invite code was not accepted. Check it and try again.",
        404: "The private preview is unavailable or has expired.",
        413: "One recording was too large. Try a shorter clip.",
        429: "The private runner is busy. Try again in a moment.",
      };
      throw new Error(messages[response.status] || "The private runner could not complete the request.");
    }
    return response;
  }

  async function submit(jobAttempt) {
    const [spoken, sample] = await Promise.all([base64(clips.consent.blob), base64(clips.sample.blob)]);
    if (jobAttempt.cancelled) return null;
    const response = await request(jobs, invite.value.trim(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ consent: true, sample, spoken_consent: spoken }),
    });
    const job = await response.json();
    if (typeof job.id !== "string" || !/^[\w-]{1,128}$/.test(job.id) ||
        typeof job.key !== "string" || !/^[\w-]{1,128}$/.test(job.key)) {
      throw new Error("The private runner returned an invalid preview.");
    }
    return job;
  }

  function removePlayback() {
    player.pause();
    player.removeAttribute("src");
    player.replaceChildren();
    player.load();
    resultUrls.forEach(url => URL.revokeObjectURL(url));
    resultUrls = [];
    result.hidden = true;
  }

  async function deleteJob(job) {
    if (!job) return true;
    try {
      await request(`${jobs}/${job.id}`, job.key, { method: "DELETE", keepalive: true });
      return true;
    } catch {
      return false;
    }
  }

  async function waitForPreview(jobAttempt) {
    const { id, key } = jobAttempt.job;
    const url = `${jobs}/${id}`;
    const signal = jobAttempt.controller.signal;
    while (!jobAttempt.cancelled) {
      const state = await (await request(url, key, { signal })).json();
      if (jobAttempt.cancelled) return;
      if (state.state === "failed") throw new Error("The runner could not create this preview. Try a clearer recording.");
      if (state.state === "ready" || state.state === "complete") {
        const [video, captions] = await Promise.all(
          ["video", "captions"].map(async name => (await request(`${url}/${name}`, key, { signal })).blob()),
        );
        if (jobAttempt.cancelled) return;
        if (video.type !== "video/mp4" || !captions.type.startsWith("text/vtt") || !video.size || !captions.size) {
          throw new Error("The private runner returned incomplete playback files.");
        }
        resultUrls = [URL.createObjectURL(video), URL.createObjectURL(captions)];
        const track = document.createElement("track");
        track.kind = "captions";
        track.label = "English";
        track.srclang = "en";
        track.default = true;
        track.src = resultUrls[1];
        player.append(track);
        player.src = resultUrls[0];
        result.hidden = false;
        jobAttempt.ready = true;
        const expirySeconds = Number.isFinite(state.expires_in) ? Math.max(1, state.expires_in) : 1200;
        jobAttempt.expiry = setTimeout(() => {
          if (attempt === jobAttempt) void clear("Your private preview has expired.");
        }, Math.min(1200, expirySeconds) * 1000);
        show("Your preview is ready. Select Play to hear it.");
        return;
      }
      if (!["running", "queued", "pending"].includes(state.state)) {
        throw new Error("The private runner returned an unknown status.");
      }
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  }

  async function generate(event) {
    event.preventDefault();
    if (submitButton.disabled) return;
    const jobAttempt = { cancelled: false, ready: false, job: null, controller: new AbortController() };
    attempt = jobAttempt;
    show("Submitting your recordings to the private runner.");
    refresh();
    try {
      jobAttempt.job = await submit(jobAttempt);
      if (jobAttempt.cancelled) {
        await deleteJob(jobAttempt.job);
        return;
      }
      clearClip("consent");
      clearClip("sample");
      invite.value = "";
      show("Generating your narration and captions. You can cancel while it runs.");
      await waitForPreview(jobAttempt);
    } catch (error) {
      if (!jobAttempt.cancelled) {
        await deleteJob(jobAttempt.job);
        if (!jobAttempt.cancelled) show(error instanceof TypeError ? "Could not reach the private runner." : error.message);
      }
    } finally {
      if (attempt === jobAttempt && !jobAttempt.removing && (!jobAttempt.ready || jobAttempt.cancelled)) attempt = null;
      refresh();
    }
  }

  async function clear(message) {
    const current = attempt;
    if (current?.removing) return;
    discardCapture();
    clearClip("consent");
    clearClip("sample");
    removePlayback();
    own.checked = false;
    invite.value = "";
    if (current) {
      current.cancelled = true;
      current.controller.abort();
      clearTimeout(current.expiry);
    }
    show(message || (current?.job ? "Removing your private preview." : "Your recordings have been cleared."));
    refresh();
    if (current?.job) {
      current.removing = true;
      const deleted = await deleteJob(current.job);
      if (attempt === current) attempt = null;
      show(message || (deleted ? "Your private preview has been removed." :
        "Playback has been cleared. The runner could not confirm deletion and will expire this preview."));
      refresh();
    }
  }

  for (const name of Object.keys(limits)) buttons[name].addEventListener("click", () => void record(name));
  invite.addEventListener("input", () => {
    if (!invite.value.trim() && capture) discardCapture();
    refresh();
  });
  own.addEventListener("change", () => {
    if (!own.checked) {
      discardCapture();
      clearClip("consent");
      clearClip("sample");
      show("Your recordings have been cleared.");
    }
    refresh();
  });
  form.addEventListener("submit", event => void generate(event));
  clearButton.addEventListener("click", () => void clear());
  deleteButton.addEventListener("click", () => void clear());
  player.addEventListener("play", () => founder?.pause());
  founder?.addEventListener("play", () => player.pause());
  rate.addEventListener("change", () => { player.playbackRate = Number(rate.value); });
  player.addEventListener("loadedmetadata", () => { player.playbackRate = Number(rate.value); });
  panel.addEventListener("toggle", () => {
    if (!panel.open) {
      discardCapture();
      Object.values(audio).forEach(element => element.pause());
      player.pause();
      refresh();
    }
  });
  window.addEventListener("pagehide", () => void clear());
  if (!available) show("Recording needs a secure page and a browser with microphone support.");
  refresh();
})();
