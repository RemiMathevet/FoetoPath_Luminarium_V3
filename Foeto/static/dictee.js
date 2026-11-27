// Dictée des PWA : un bouton 🎙 sous chaque <textarea data-dictee>. Toucher = enregistrer, toucher = arrêter
// (60 s max). Le clip part au hub (/dictee/api/clip → service de dictée du P620) et le texte Whisper s'ajoute
// à la fin du champ, modifiable. Un envoi raté garde le clip : le bouton devient « renvoyer ».
//   <script src="/static/dictee.js" data-module="macro_frais"></script>   — dossier = ?dossier= de l'URL
(function () {
  if (!navigator.mediaDevices || !window.MediaRecorder) return;
  const MODULE = document.currentScript.dataset.module || "", MAX = 60, REPOS = "🎙 Dicter";
  const dossier = () => (new URLSearchParams(location.search).get("dossier") || "").trim();
  let actif = null;   // un seul enregistrement à la fois

  async function envoyer(ta, b, fd) {
    b.disabled = true; b.textContent = "… transcription";
    try {
      const r = await fetch("/dictee/api/clip", { method: "POST", body: fd, credentials: "same-origin" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
      if (d.texte) {
        ta.value = (ta.value.trim() ? ta.value.trimEnd() + " " : "") + d.texte;
        ta.dispatchEvent(new Event("input", { bubbles: true }));
      }
      b._clip = null; b.textContent = REPOS;
    } catch (e) {
      b._clip = fd; b.textContent = "↻ renvoyer (" + e.message + ")";
    }
    b.disabled = false;
  }

  async function demarrer(ta, b) {
    if (actif) actif.stop();
    const n = dossier();
    if (!n || n === "—") { alert("Numéro de dossier manquant"); return; }
    let flux;
    try { flux = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (e) { b.textContent = "🎙 micro refusé"; return; }
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
    const rec = new MediaRecorder(flux, mime ? { mimeType: mime } : {}), morceaux = [];
    let t = 0;
    const tic = setInterval(() => { t++; b.textContent = "⏹ " + t + " s"; if (t >= MAX) rec.stop(); }, 1000);
    rec.ondataavailable = e => { if (e.data.size) morceaux.push(e.data); };
    rec.onstop = () => {
      clearInterval(tic); flux.getTracks().forEach(x => x.stop()); actif = null;
      const blob = new Blob(morceaux, { type: rec.mimeType || "audio/webm" });
      const fd = new FormData();
      fd.append("audio", blob, "clip." + (blob.type.includes("mp4") ? "m4a" : "webm"));
      fd.append("dossier", n); fd.append("module", MODULE); fd.append("champ", ta.id);
      envoyer(ta, b, fd);
    };
    rec.start();
    actif = { b, stop: () => { if (rec.state !== "inactive") rec.stop(); } };
    b.textContent = "⏹ 0 s";
  }

  function lier(ta) {
    ta.dataset.dicteeLie = "1";
    const b = document.createElement("button");
    b.type = "button"; b.textContent = REPOS;
    b.style.cssText = "display:block;margin-top:4px;padding:4px 10px;border-radius:6px;border:1px solid #888;" +
                      "background:none;color:inherit;font-size:.9em;cursor:pointer";
    b.onclick = () => b._clip ? envoyer(ta, b, b._clip) : actif && actif.b === b ? actif.stop() : demarrer(ta, b);
    ta.insertAdjacentElement("afterend", b);
  }
  const tout = () => document.querySelectorAll("textarea[data-dictee]:not([data-dictee-lie])").forEach(lier);
  // Boutons seulement si Litanicus (le service de dictée du P620) répond ; la requête réveille aussi Omni.
  fetch("/dictee/api/reveil", { method: "POST", credentials: "same-origin" }).then(r => r.json()).then(d => {
    if (d.service === false) return;
    tout();
    new MutationObserver(tout).observe(document.body, { childList: true, subtree: true });   // lésions ajoutées
  }).catch(() => {});
})();
