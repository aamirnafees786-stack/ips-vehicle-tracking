(function () {
    "use strict";
    var activeDialog = null, activeForm = null, activeSubmitter = null, previousFocus = null;

    var confirmationAudioContext = null;

    async function playConfirmationSound(kind) {
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            if (!confirmationAudioContext) confirmationAudioContext = new AudioCtx();
            var ctx = confirmationAudioContext;
            if (ctx.state === "suspended") await ctx.resume();
            if (ctx.state !== "running") return;

            var tones = {open: 660, confirm: 880, cancel: 440};
            var duration = 0.16;
            var start = ctx.currentTime;
            var oscillator = ctx.createOscillator();
            var gain = ctx.createGain();
            oscillator.type = "sine";
            oscillator.frequency.setValueAtTime(tones[kind] || tones.open, start);
            gain.gain.setValueAtTime(0.0001, start);
            gain.gain.exponentialRampToValueAtTime(0.13, start + 0.015);
            gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);
            oscillator.connect(gain);
            gain.connect(ctx.destination);
            oscillator.start(start);
            oscillator.stop(start + duration + 0.02);
        } catch (_) {
            // Sound is optional; confirmation must always work.
        }
    }

    async function closeDialog(confirmed) {
        if (!activeDialog) return;
        await playConfirmationSound(confirmed ? "confirm" : "cancel");
        var dialog = activeDialog, form = activeForm, submitter = activeSubmitter;
        activeDialog = activeForm = activeSubmitter = null;
        dialog.remove();
        if (confirmed && form && form.isConnected) {
            form.dataset.ipsConfirmationPassed = "true";
            if (typeof form.requestSubmit === "function") {
                if (submitter && submitter.form === form && !submitter.disabled) form.requestSubmit(submitter);
                else form.requestSubmit();
            } else HTMLFormElement.prototype.submit.call(form);
        } else if (previousFocus && previousFocus.isConnected) previousFocus.focus();
        previousFocus = null;
    }

    async function showConfirmation(form, submitter) {
        if (activeDialog) return;
        activeForm = form;
        activeSubmitter = submitter || null;
        previousFocus = document.activeElement;

        var overlay = document.createElement("div");
        overlay.className = "ips-confirm-overlay";
        overlay.setAttribute("role", "presentation");
        var panel = document.createElement("section");
        panel.className = "ips-confirm-dialog";
        panel.setAttribute("role", "alertdialog");
        panel.setAttribute("aria-modal", "true");
        panel.setAttribute("aria-labelledby", "ips-confirm-title");
        panel.setAttribute("aria-describedby", "ips-confirm-message");

        var title = document.createElement("h2");
        title.id = "ips-confirm-title";
        title.textContent = "Please Confirm";
        var message = document.createElement("p");
        message.id = "ips-confirm-message";
        message.textContent = form.getAttribute("data-confirm") || "Are you sure you want to continue?";
        var actions = document.createElement("div");
        actions.className = "ips-confirm-actions";
        var cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "ips-confirm-cancel";
        cancel.textContent = "Cancel";
        cancel.addEventListener("click", function () { closeDialog(false); });
        var confirm = document.createElement("button");
        confirm.type = "button";
        confirm.className = "ips-confirm-submit";
        confirm.textContent = "Confirm";
        confirm.addEventListener("click", function () { closeDialog(true); });

        actions.append(cancel, confirm);
        panel.append(title, message, actions);
        overlay.appendChild(panel);
        document.body.appendChild(overlay);
        activeDialog = overlay;
        await playConfirmationSound("open");
        cancel.focus();

        overlay.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                event.preventDefault();
                closeDialog(false);
            } else if (event.key === "Tab") {
                event.preventDefault();
                (document.activeElement === cancel ? confirm : cancel).focus();
            }
        });
        overlay.addEventListener("click", function (event) {
            if (event.target === overlay) closeDialog(false);
        });
    }

    var style = document.createElement("style");
    style.textContent =
        ".ips-confirm-overlay{position:fixed;inset:0;z-index:1000000;display:flex;align-items:center;justify-content:center;padding:18px;background:rgba(7,20,34,.68);font-family:Arial,sans-serif}" +
        ".ips-confirm-dialog{width:min(440px,100%);box-sizing:border-box;padding:22px;background:#fff;color:#172b3a;border-radius:14px;box-shadow:0 16px 50px #0005}" +
        ".ips-confirm-dialog h2{margin:0 0 12px;font-size:20px}.ips-confirm-dialog p{line-height:1.55;overflow-wrap:anywhere}" +
        ".ips-confirm-actions{display:flex;justify-content:flex-end;gap:10px;margin-top:22px}" +
        ".ips-confirm-actions button{min-height:44px;padding:10px 20px;border:0;border-radius:8px;font-weight:700;cursor:pointer}" +
        ".ips-confirm-cancel{background:#e8edf2;color:#172b3a}.ips-confirm-submit{background:#102b46;color:#fff}" +
        ".ips-confirm-actions button:focus-visible{outline:3px solid #2995d3;outline-offset:3px}" +
        "@media(max-width:480px){.ips-confirm-dialog{padding:18px}.ips-confirm-actions button{flex:1}}";
    document.head.appendChild(style);

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!(form instanceof HTMLFormElement)) return;
        if (form.dataset.ipsConfirmationPassed === "true") {
            delete form.dataset.ipsConfirmationPassed;
            return;
        }
        if (!form.hasAttribute("data-confirm")) return;
        if ((form.method || "get").toLowerCase() !== "post") return;
        event.preventDefault();
        event.stopImmediatePropagation();
        showConfirmation(form, event.submitter || null);
    }, true);
})();
