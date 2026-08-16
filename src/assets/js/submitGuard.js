/*
 * Stops a form being posted twice.
 *
 * Nothing on the site guarded against this, and on a judge it costs real
 * money: a contest problem has a fixed number of attempts, so a double
 * click on "Submit" spent one of them on a duplicate answer. Impatient
 * double clicks on slow pages (grading, contest creation) also produced
 * duplicate rows.
 *
 * On the first submit the form is latched and every button inside it is
 * disabled. The submitting button keeps its width and swaps its label for
 * a spinner, so the row does not reflow while the request is in flight.
 *
 * Opt out on a specific form with `data-allow-resubmit`.
 */
(function () {
    "use strict";

    var LATCH = "data-submitting";

    function busyLabel(button) {
        // Freeze the current width first: replacing the text with a spinner
        // would otherwise shrink the button and shift whatever sits beside it.
        var rect = button.getBoundingClientRect();
        if (rect.width) {
            button.style.minWidth = Math.ceil(rect.width) + "px";
        }
        button.dataset.idleLabel = button.innerHTML;
        button.innerHTML =
            '<span class="submit-guard__spinner" aria-hidden="true"></span>' +
            '<span class="visually-hidden">Working…</span>';
    }

    function release(form) {
        form.removeAttribute(LATCH);
        form.querySelectorAll("[data-submit-guard-disabled]").forEach(function (el) {
            el.disabled = false;
            el.removeAttribute("data-submit-guard-disabled");
            if (el.dataset.idleLabel !== undefined) {
                el.innerHTML = el.dataset.idleLabel;
                delete el.dataset.idleLabel;
                el.style.minWidth = "";
            }
        });
    }

    document.addEventListener(
        "submit",
        function (event) {
            var form = event.target;
            if (!(form instanceof HTMLFormElement)) return;
            if (form.hasAttribute("data-allow-resubmit")) return;

            if (form.hasAttribute(LATCH)) {
                event.preventDefault();
                event.stopImmediatePropagation();
                return;
            }

            // A form the browser considers invalid never actually submits, so
            // latching here would lock the user out of their own form.
            if (typeof form.checkValidity === "function" && !form.checkValidity()) {
                return;
            }

            form.setAttribute(LATCH, "1");

            var submitter = event.submitter;
            form.querySelectorAll('button, input[type="submit"], input[type="button"]').forEach(
                function (el) {
                    if (el.disabled) return;
                    // Disabling the clicked submitter before the browser has
                    // serialised the form would drop its name/value pair, so
                    // defer to the next tick -- by then the payload is built.
                    if (el === submitter && el.tagName === "BUTTON") {
                        busyLabel(el);
                    }
                    el.setAttribute("data-submit-guard-disabled", "1");
                    setTimeout(function () {
                        el.disabled = true;
                    }, 0);
                }
            );
        },
        true
    );

    // Browsers restore the previous page from the back/forward cache exactly as
    // it was left -- including the latch. Without this, going back to a form
    // you already submitted leaves it permanently dead.
    window.addEventListener("pageshow", function (event) {
        if (!event.persisted) return;
        document.querySelectorAll("form[" + LATCH + "]").forEach(release);
    });
})();
