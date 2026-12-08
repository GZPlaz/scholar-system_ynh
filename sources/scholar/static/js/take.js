/* Online test taking: countdown, autosave, navigator, submit confirmation, and the test's
   security rules (full screen, leaving the page, copy/paste). The browser only reports what
   happens; the server counts, decides and locks. */
(function () {
  "use strict";
  var form = document.getElementById("take-form");
  if (!form) return;
  var preview = form.hasAttribute("data-preview");
  var saveUrl = form.getAttribute("data-save-url");
  var statusUrl = form.getAttribute("data-status-url");
  var eventUrl = form.getAttribute("data-event-url");
  var wantFullscreen = form.hasAttribute("data-fullscreen");
  var blockCopy = form.hasAttribute("data-block-copy");
  var stateEl = document.getElementById("save-state");
  var timerEl = document.getElementById("timer");
  var pausedGate = document.getElementById("paused-gate");
  var fullscreenGate = document.getElementById("fullscreen-gate");
  var remaining = timerEl ? parseInt(timerEl.getAttribute("data-remaining"), 10) : null;
  var dirty = false, saving = false, submitted = false, locked = false;
  var csrf = (form.querySelector("input[name=csrf_token]") || {}).value || "";

  function setState(text) { if (stateEl) stateEl.textContent = text; }

  function formatTime(s) {
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    var mm = (h ? String(m).padStart(2, "0") : String(m)), ss = String(sec).padStart(2, "0");
    return (h ? h + ":" : "") + mm + ":" + ss;
  }

  function leaveTo(url) {
    submitted = true;
    window.onbeforeunload = null;
    window.location.href = url;
  }

  /* Server state: time left, paused, closed or signed out. */
  function applyState(resp, body) {
    if ((resp.status === 409 || resp.status === 401 || resp.status === 403) && body.redirect) { leaveTo(body.redirect); return false; }
    if (typeof body.remaining === "number") remaining = body.remaining;
    setLocked(!!body.locked, body.lock_reason);
    return true;
  }

  function setLocked(on, reason) {
    if (on === locked) return;
    locked = on;
    if (pausedGate) {
      pausedGate.hidden = !on;
      var why = document.getElementById("paused-reason");
      if (why && reason) why.textContent = reason + ".";
    }
    form.classList.toggle("is-hidden", on);
    if (!on) setState("Your proctor let you continue.");
  }

  function post(url, data) {
    return fetch(url, {
      method: "POST",
      body: data,
      credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json" }
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (body) { return [resp, body]; });
    });
  }

  function report(kind) {
    if (preview || submitted || !eventUrl) return;
    var data = new FormData();
    data.append("kind", kind);
    data.append("csrf_token", csrf);
    post(eventUrl, data).then(function (r) {
      if (applyState(r[0], r[1]) && r[1].warning) warn(r[1].warning);
    }).catch(function () {});
  }

  /* Tell the student, on return, that leaving was recorded and how close they are to a pause. */
  var awayWarning = document.getElementById("away-warning");
  function warn(info) {
    if (!awayWarning || locked) return;
    var text = "Leaving the test page is recorded for your teacher.";
    if (info.limit) {
      var left = info.limit - info.count;
      text = "This was exit " + info.count + " of " + info.limit + ". " +
        (left > 0 ? "After " + left + " more, your test is paused until your proctor lets you continue." : "Your test is now paused.");
    }
    document.getElementById("away-text").textContent = text;
    awayWarning.hidden = false;
  }
  if (awayWarning) document.getElementById("away-ok").addEventListener("click", function () { awayWarning.hidden = true; });

  function updateNavigator() {
    document.querySelectorAll(".question[data-item]").forEach(function (q) {
      var id = q.getAttribute("data-item");
      var answered = false;
      q.querySelectorAll("input, textarea").forEach(function (input) {
        if (input.type === "hidden") return;
        if ((input.type === "radio" || input.type === "checkbox") ? input.checked : input.value.trim() !== "") answered = true;
      });
      var link = document.querySelector('.qnav a[data-item="' + id + '"]');
      if (link) link.classList.toggle("answered", answered);
    });
    var total = document.querySelectorAll(".question[data-item]").length;
    var done = document.querySelectorAll(".qnav a.answered").length;
    var counter = document.getElementById("answered-count");
    if (counter) counter.textContent = done + " / " + total + " answered";
    return total - done;
  }

  function save(force) {
    if (preview || submitted || saving || locked || (!dirty && !force)) return Promise.resolve();
    saving = true;
    dirty = false;
    setState("Saving…");
    return post(saveUrl, new FormData(form)).then(function (r) {
      var resp = r[0], body = r[1];
      if (!applyState(resp, body)) return;
      if (resp.status === 423) { dirty = true; return; }
      if (!resp.ok || !body.ok) throw new Error("save failed");
      setState("All changes saved " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
    }).catch(function () {
      dirty = true;
      setState("Not saved: check your connection. Retrying…");
    }).finally(function () { saving = false; });
  }

  function poll() {
    if (preview || submitted || !statusUrl) return;
    fetch(statusUrl, { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (resp) { return resp.json().catch(function () { return {}; }).then(function (body) { applyState(resp, body); }); })
      .catch(function () {});
  }

  form.addEventListener("input", function () { dirty = true; updateNavigator(); setState(preview ? "Preview: answers are not saved" : "Unsaved changes"); });
  form.addEventListener("change", function () { dirty = true; updateNavigator(); save(); });
  setInterval(function () { save(); }, 15000);
  setInterval(poll, 8000);

  // flag for review
  document.querySelectorAll(".flag-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var id = btn.getAttribute("data-item");
      var link = document.querySelector('.qnav a[data-item="' + id + '"]');
      var on = !btn.classList.contains("btn-primary");
      btn.classList.toggle("btn-primary", on);
      btn.textContent = on ? "Flagged" : "Flag for review";
      if (link) link.classList.toggle("flagged", on);
    });
  });

  if (timerEl && !isNaN(remaining)) {
    var tick = function () {
      timerEl.textContent = formatTime(Math.max(0, remaining));
      timerEl.classList.toggle("warn", remaining <= 300 && remaining > 60);
      timerEl.classList.toggle("danger", remaining <= 60);
      if (remaining <= 0 && !preview && !submitted) {
        submitted = true;
        setState("Time is up: submitting…");
        window.onbeforeunload = null;
        HTMLFormElement.prototype.submit.call(form);
        return;
      }
      remaining -= 1;
    };
    tick();
    setInterval(tick, 1000);
  }

  form.addEventListener("submit", function (event) {
    if (preview) { event.preventDefault(); alert("This is a preview: nothing is submitted."); return; }
    if (event.submitter && event.submitter.hasAttribute("data-no-confirm")) {
      submitted = true; // moving to the next question: the page is replaced, no question asked
      window.onbeforeunload = null;
      return;
    }
    var left = updateNavigator();
    var msg = left > 0 ? "You have " + left + " unanswered question(s). Submit anyway? You cannot change your answers afterwards."
                       : "Submit your answers? You cannot change them afterwards.";
    if (!window.confirm(msg)) { event.preventDefault(); return; }
    submitted = true;
    window.onbeforeunload = null;
  });

  // Reloading or leaving the page also fires "hidden": that is not leaving the test to look
  // something up (closing the test is handled by "one sitting" on the server), so ignore it.
  var unloading = false;
  window.onbeforeunload = function () {
    unloading = true;
    window.setTimeout(function () { unloading = false; }, 3000); // the student chose to stay
    if (!preview && dirty && !submitted) { save(true); return "Your latest answers may not be saved yet."; }
  };
  window.addEventListener("pagehide", function () { unloading = true; });

  /* ---- leaving the test page ---- */
  var lastAway = 0, isAway = false;
  /* iPad and iPhone Safari fire blur / focus loss whenever system bars slide in (scrolling up, the full
     screen button, the status bar), without the student leaving anything. Only a hidden page counts there. */
  var isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  /* Entering or leaving full screen shakes focus and visibility for a moment: that is not leaving the test. */
  var settleUntil = 0;
  function away(kind) {
    if (unloading || submitted) return;
    var now = Date.now();
    if (kind !== "fullscreen_exit" && now < settleUntil) return;
    isAway = true;
    if (now - lastAway < 1500) return; // blur and visibilitychange fire together
    lastAway = now;
    save(true);
    report(kind);
  }
  function back() {
    if (!isAway) return;
    isAway = false;
    report("focus_returned"); // the server times the absence and decides whether it counts
  }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") away("focus_lost"); else back();
  });
  window.addEventListener("blur", function () { if (!isIOS && !document.hasFocus()) away("focus_lost"); });
  window.addEventListener("focus", back);

  /* ---- full screen ---- */
  if (wantFullscreen && !preview && fullscreenGate) {
    var root = document.documentElement;
    // Safari on iPad only has the prefixed version before iPadOS 16.4.
    var fsElement = function () { return document.fullscreenElement || document.webkitFullscreenElement || null; };
    var fsRequest = root.requestFullscreen || root.webkitRequestFullscreen;
    var fsSupported = !!(fsRequest && (document.fullscreenEnabled || document.webkitFullscreenEnabled));
    var gate = function () {
      var outside = !fsElement();
      fullscreenGate.hidden = !outside;
      form.classList.toggle("is-hidden", outside || locked);
    };
    if (fsSupported) {
      var exitTimer = null;
      document.getElementById("enter-fullscreen").addEventListener("click", function () {
        settleUntil = Date.now() + 2500;
        var result = fsRequest.call(root);
        if (result && result.catch) result.catch(function () {});
      });
      var changed = function () {
        settleUntil = Date.now() + 2500;
        window.clearTimeout(exitTimer);
        gate(); // the questions hide at once when full screen ends
        if (fsElement()) { exitTimer = null; back(); return; }
        if (submitted) return;
        // Safari can drop out and straight back in (scrolling, system bars): count it only if it lasts.
        exitTimer = window.setTimeout(function () {
          exitTimer = null;
          if (!fsElement() && !submitted) { settleUntil = 0; away("fullscreen_exit"); }
        }, 1500);
      };
      document.addEventListener("fullscreenchange", changed);
      document.addEventListener("webkitfullscreenchange", changed);
      gate();
    } else {
      report("fullscreen_unsupported"); // e.g. iPhone Safari: recorded, not blocked
    }
  }

  /* ---- tablets: another app beside the test (Split View, Stage Manager, a second window) ----
     The test window then no longer fills the screen. On a computer windows rarely fill the screen,
     so this only applies to touch tablets. iOS reports the screen in portrait whatever the
     orientation, so compare with the side that matches the window's current shape. */
  var splitGate = document.getElementById("split-gate");
  var isTablet = isIOS || (navigator.maxTouchPoints > 1 && /Android/i.test(navigator.userAgent) && !/Mobile/i.test(navigator.userAgent));
  if (form.hasAttribute("data-block-split") && isTablet && !preview && splitGate && window.screen) {
    var splitTimer = null, isSplit = false;
    var narrow = function () {
      var landscape = window.innerWidth > window.innerHeight;
      var full = landscape ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height);
      return full > 0 && window.innerWidth < full * 0.85;
    };
    var checkSplit = function () {
      window.clearTimeout(splitTimer);
      splitTimer = window.setTimeout(function () {  // rotating the iPad resizes for a moment
        var now = narrow();
        if (now === isSplit) return;
        isSplit = now;
        splitGate.hidden = !now;
        form.classList.toggle("is-hidden", now || locked);
        if (now) { settleUntil = 0; away("split_screen"); } else { back(); }
      }, 700);
    };
    window.addEventListener("resize", checkSplit);
    window.addEventListener("orientationchange", checkSplit);
    checkSplit();
  }

  /* ---- copy, paste, context menu, printing, dragging text in or out ---- */
  if (blockCopy && !preview) {
    ["copy", "cut"].forEach(function (type) {
      document.addEventListener(type, function (e) { e.preventDefault(); report("copy_blocked"); });
    });
    document.addEventListener("paste", function (e) { e.preventDefault(); report("paste_blocked"); });
    document.addEventListener("drop", function (e) { e.preventDefault(); report("paste_blocked"); });
    document.addEventListener("dragover", function (e) { e.preventDefault(); });
    // dragging question text into another app (iPad drag and drop, a second window)
    document.addEventListener("dragstart", function (e) { e.preventDefault(); });
    document.addEventListener("contextmenu", function (e) { e.preventDefault(); report("contextmenu_blocked"); });
    // text arriving by other routes: the iPad keyboard's paste key, Universal Clipboard, dropping into a field
    document.addEventListener("beforeinput", function (e) {
      var kind = e.inputType || "";
      if (kind === "insertFromPaste" || kind === "insertFromPasteAsQuotation" || kind === "insertFromDrop" || kind === "insertFromYank") {
        e.preventDefault();
        report("paste_blocked");
      }
    }, true);
    // keyboard shortcuts for copy, paste, print, save, find and view source (a keyboard on an iPad too)
    document.addEventListener("keydown", function (e) {
      if (!(e.ctrlKey || e.metaKey)) return;
      var key = (e.key || "").toLowerCase();
      if (["c", "x", "v", "p", "s", "f", "u", "g"].indexOf(key) !== -1) {
        e.preventDefault();
        if (key === "p") report("print_blocked");
      }
    }, true);
    window.addEventListener("beforeprint", function () { report("print_blocked"); });
    document.body.classList.add("no-print-test");
    // no selecting question text: that is what opens Look Up, Translate, Search Web and Share on an iPad
    document.body.classList.add("no-select-test");
  }

  /* ---- spell check and autocorrect off: also refuse the browser's suggested replacements ---- */
  if (!preview) {
    document.querySelectorAll("[data-no-aids]").forEach(function (field) {
      field.addEventListener("beforeinput", function (e) {
        if (e.inputType === "insertReplacementText") e.preventDefault();
      });
    });
  }

  updateNavigator();
})();
